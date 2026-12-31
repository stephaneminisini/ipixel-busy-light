# Install on Linux

You need Python 3.10 or newer, Bluetooth (BlueZ), and the panel in range.

## 1. Get the code

```bash
git clone https://github.com/stephaneminisini/ipixel-busy-light.git ~/dev/ipixel-busy-light
cd ~/dev/ipixel-busy-light
python3 -m venv .venv
.venv/bin/pip install -e .            # Reclaim only
.venv/bin/pip install -e ".[google]"  # with Google Calendar support
```

## 2. Find the panel

Close the iPixel phone app (the panel accepts one connection), then:

```bash
.venv/bin/ipixel-busy-light scan
```

It prints the panel's name and Bluetooth address.

## 3. Configure

```bash
cp .env.example .env && chmod 600 .env
```

Fill in every value in `.env`: put the address from step 2 in
`PANEL_BLE_ADDRESS`, and leave `LOG_FILE` out (it is for Windows). See
[Configure](../README.md#configure) for the calendar set-up and active hours.

## 4. Try it

```bash
.venv/bin/ipixel-busy-light status   # print the current status, panel untouched
.venv/bin/ipixel-busy-light run      # run in the foreground; Ctrl-C blanks the panel
```

## 5. Run it as a service

```bash
mkdir -p ~/.config/systemd/user
cp systemd/ipixel-busy-light.service ~/.config/systemd/user/
# edit WorkingDirectory and ExecStart if you cloned somewhere else
systemctl --user daemon-reload
systemctl --user enable --now ipixel-busy-light
journalctl --user -u ipixel-busy-light -f
```

To keep it running while you are logged out: `loginctl enable-linger $USER`.

Stop it with `systemctl --user stop ipixel-busy-light`; the panel turns off.

### Blanking before sleep

Before the computer sleeps, the service turns the panel off. Linux waits at
most `InhibitDelayMaxSec` (default 5 seconds) for that, and a Bluetooth update
can take about as long. To give it more time:

```bash
sudo mkdir -p /etc/systemd/logind.conf.d
printf '[Login]\nInhibitDelayMaxSec=15\n' | sudo tee /etc/systemd/logind.conf.d/ipixel-busy-light.conf
sudo systemctl restart systemd-logind   # or reboot; restarting logind may end your desktop session
```

## 6. Show your own messages (optional)

`say`, `busy` and `clear` put a message or BUSY on the panel by hand. See
[Messages and overrides](../README.md#messages-and-overrides), including a
shell shortcut.

## Update

```bash
git pull
.venv/bin/pip install -e .   # or -e ".[google]"
systemctl --user restart ipixel-busy-light
```

Check `.env.example` for new settings after an update; the service lists any
missing ones in the journal and stops.

## Uninstall

```bash
systemctl --user disable --now ipixel-busy-light
rm ~/.config/systemd/user/ipixel-busy-light.service
rm -rf ~/dev/ipixel-busy-light
```
