# Install on Windows

You need Windows 10 (version 1709 or later) or Windows 11 with Bluetooth
turned on, and the panel in range. You do not need admin rights, and you do
not pair the panel in Windows settings.

Run every command below in **PowerShell**.

> Windows support is new. If something does not work, please
> [open an issue](https://github.com/stephaneminisini/ipixel-busy-light/issues).

## 1. Install Python

Install Python 3.10 or newer:

```powershell
winget install -e --id Python.Python.3.12
```

Or download it from [python.org](https://www.python.org/downloads/windows/) and
tick **Add python.exe to PATH**. Open a new PowerShell window afterwards.

## 2. Get the code

With git:

```powershell
git clone https://github.com/stephaneminisini/ipixel-busy-light.git
cd ipixel-busy-light
```

Or download the ZIP from the GitHub page (**Code > Download ZIP**), extract it,
and `cd` into the extracted folder.

Then install:

```powershell
py -m venv .venv
.venv\Scripts\pip install .            # Reclaim only
.venv\Scripts\pip install ".[google]"  # with Google Calendar support
```

## 3. Find the panel

Close the iPixel phone app (the panel accepts one connection), then:

```powershell
.venv\Scripts\ipixel-busy-light scan
```

It prints the panel's name and Bluetooth address.

## 4. Configure

```powershell
Copy-Item .env.example .env
notepad .env
```

Fill in every value:

- `PANEL_BLE_ADDRESS`: the address from step 3.
- `LOG_FILE`: remove the `#` in front of it. The example
  `${LOCALAPPDATA}/ipixel-busy-light/busy-light.log` works as is.
- The calendar settings and active hours: see [Configure](../README.md#configure).
  For Google Calendar, keep `GOOGLE_TOKEN_DIR` inside your user folder (for
  example `${LOCALAPPDATA}/ipixel-busy-light/tokens`) so only you can read the
  sign-in tokens.

## 5. Try it

```powershell
.venv\Scripts\ipixel-busy-light status   # print the current status, panel untouched
.venv\Scripts\ipixel-busy-light run      # Ctrl+C stops it and turns the panel off
```

`run` writes its log to `LOG_FILE`, not to the window. If the settings are
wrong, both commands list the problems and stop.

## 6. Start it at sign-in

This puts a shortcut in your Startup folder that runs the app in the
background, with no window. Run it from the project folder:

```powershell
$startup = [Environment]::GetFolderPath("Startup")
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut("$startup\ipixel-busy-light.lnk")
$link.TargetPath = "$PWD\.venv\Scripts\ipixel-busy-light-bg.exe"
$link.Arguments = "run"
$link.WorkingDirectory = "$PWD"
$link.Save()
Start-Process "$startup\ipixel-busy-light.lnk"
```

The last line starts it now. From then on it starts each time you sign in.

Check that it is running and read its log:

```powershell
Get-Process ipixel-busy-light-bg
Get-Content "$env:LOCALAPPDATA\ipixel-busy-light\busy-light.log" -Tail 20 -Wait
```

## 7. Show your own messages (optional)

`say`, `busy` and `clear` put a message or BUSY on the panel by hand. See
[Messages and overrides](../README.md#messages-and-overrides), including a
PowerShell shortcut.

## Stop it

```powershell
Stop-Process -Name ipixel-busy-light-bg
```

This ends the app straight away, so the panel keeps its last status until the
app runs again. Turn the panel off by hand if you need to. Stop the
background app before running `run` in a window, or the two will fight over
the panel.

## Update

```powershell
Stop-Process -Name ipixel-busy-light-bg
git pull                                # or download the ZIP again
.venv\Scripts\pip install .             # or ".[google]"
Start-Process "$([Environment]::GetFolderPath('Startup'))\ipixel-busy-light.lnk"
```

Check `.env.example` for new settings after an update. If one is missing, the
background app stops at once; run `.venv\Scripts\ipixel-busy-light status` to
see which.

## Uninstall

```powershell
Stop-Process -Name ipixel-busy-light-bg
Remove-Item "$([Environment]::GetFolderPath('Startup'))\ipixel-busy-light.lnk"
```

Then delete the project folder and, if you like,
`%LOCALAPPDATA%\ipixel-busy-light`.

## Troubleshooting

- **The background app exits at once:** the settings have a problem, and it
  has no window to show it. Run `.venv\Scripts\ipixel-busy-light status` to
  see the list.
- **`scan` finds nothing:** check that Bluetooth is on (Settings > Bluetooth &
  devices), the panel is powered, and the phone app is closed.
- **The panel shows a status after hours:** the PC went to sleep, shut down, or
  the app was stopped before the hours ended. The panel keeps its last status
  until the app runs again.
- **Panel does not update:** move it closer to the PC; each update takes a few
  seconds even with a good signal.
