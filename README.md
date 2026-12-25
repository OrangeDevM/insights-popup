# Insights Capture External Popup

A lightweight, click-through, always-on-top status popup for **Insights Capture V3** on Windows. Built because Insights Capture's Overwolf-injected popup can fail to appear in some games, dual-process launches, or scaling configurations.

## Features

- **Automatic popups** when recording starts (`RECORDING` + live ticking timer), stops (`SAVED` + clip duration), detects a game (`GAME READY`), or skips an unsupported game (`UNSUPPORTED`).
- **Global `Alt+X` shortcut** via a pass-through `WH_KEYBOARD_LL` hook — never conflicts with Insights Capture's own `Alt+X` widget binding.
- **Click-through & never steals focus** (`WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_TRANSPARENT`) with DPI awareness and Windows 11 rounded corners.
- **Live log watcher** reading `%APPDATA%\Insights Capture\logs\ow-services.log` (handles log rotation) plus an `.mp4` fallback watcher on your Insights library folder.
- **Soft synthesized audio chimes** on recording start/stop (helpful for legacy exclusive fullscreen games where Windows blocks external desktop windows).
- **Native Win32 system tray icon** with Pin, Keep Visible While Recording, Sound Chime, Corner Position, Open Config, Open Insights Log, Restart as Admin, and Quit.
- **Admin support** (`--replace` flag) for elevated games so `Alt+X` isn't blocked by Windows UIPI.
- **Zero third-party runtime dependencies** (pure Python stdlib: `tkinter`, `ctypes`, `winsound`, `sqlite3`).

## Usage

### Standalone EXE
Run `InsightsPopup.exe` (or pass `--replace` to replace an existing instance):
- **`Alt+X`** — Show / hide the popup anywhere
- **Tray left-click** — Toggle popup
- **Tray right-click** — Settings, pin, position, Restart as Admin, Quit

### Configuration (`config.json`)
```json
{
  "hotkey": "Alt+X",
  "position": "top-right",
  "margin": 24,
  "opacity": 0.92,
  "toast_seconds": 4.5,
  "always_show_while_recording": false,
  "show_on_game_launch": true,
  "show_on_start_app": true,
  "sound": true,
  "insights_log_path": "",
  "library_path": ""
}
```
Leave `insights_log_path` and `library_path` empty to auto-detect from Insights Capture's default `%APPDATA%` folder and database.

## Build From Source

Requires Python 3.12+ and PyInstaller:

```powershell
python -m PyInstaller --noconfirm --clean --onefile --noconsole `
    --name "InsightsPopup" `
    --icon "icon.ico" `
    --add-data "icon.ico;." `
    --distpath "." `
    "insights_popup.pyw"
```

## Notes

- Works visually in **Borderless Windowed**, **Windowed**, **DX12**, and **DX11 Fullscreen Optimizations**. Legacy DX9/DX11 exclusive fullscreen blocks all non-injected desktop windows (audio chimes still play).
- For games running as Administrator, launch `InsightsPopup.exe` as Administrator (or use **Restart as Admin** from the tray menu).
