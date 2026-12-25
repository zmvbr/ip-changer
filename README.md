# IP Changer

A Windows desktop app that changes your public IP address through [Tor](https://www.torproject.org/). Pick a country, press Connect, and get a new IP whenever you want one.

![IP Changer connected through Japan](docs/screenshot.png)

## Features

- **One-click connect.** If Tor is missing, the app downloads the official Tor Expert Bundle from `torproject.org`.
- **Exit country.** Choose from 17 countries, or let Tor pick any.
- **Rotate IP.** Ask Tor for a new route by hand, or on a timer: 5, 15, 30 or 60 minutes.
- **System proxy.** Sends apps that use the Windows proxy settings through Tor.
- **Keeps running.** Closing the window does not disconnect you.
- **Home IP warning.** Save your home IP and the app warns you if it shows while you are connected.
- **Chrome extension.** Optional. Turns the proxy on or off for Chrome only.
- **Command line.** Everything in `ipchanger.py`, with proxy profiles and a watch mode.
- **Light and dark themes.**

## Requirements

- Windows 10 or 11, 64-bit
- [Python](https://www.python.org/downloads/) 3.10 or newer, on your `PATH`. No pip packages are needed.
- [WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/) for the desktop app. Windows 11 already has it.

## Quick start

No build needed. Download or clone this repository, then double-click `IP-Changer.bat`. It starts the background service and opens the app in an Edge or Chrome window.

1. Choose an **Exit country**.
2. Press **Connect**. The first run also downloads Tor.
3. Press **Rotate IP** when you want a different address.
4. Press **Disconnect** when you are done.

> [!IMPORTANT]
> Disconnect before you shut down Windows. The proxy setting survives a restart but Tor does not, so you would come back to no internet. See [Troubleshooting](#troubleshooting).

## Build the desktop app

The native window needs [Node.js](https://nodejs.org/) and [Rust](https://www.rust-lang.org/tools/install), including the Microsoft C++ Build Tools.

```powershell
npm install
npm run tauri build -- --no-bundle
```

The app is written to `src-tauri/target/release/ip-changer.exe`. Keep it inside the project folder: it looks for `daemon.py` in its own folder and the folders above it.

`--no-bundle` skips the installer, which does not include the Python service yet.

## Chrome extension

1. Open `chrome://extensions` and turn on **Developer mode**.
2. Press **Load unpacked** and select the `chrome_extension` folder.
3. Connect in IP Changer, then turn the extension on.

## Command line

```powershell
python ipchanger.py                                  # Interactive menu
python ipchanger.py status                           # Current IP and backend status
python ipchanger.py doctor                           # Check your setup
python ipchanger.py set-location Singapore --verify  # Change exit country
python ipchanger.py rotate --verify                  # Get a new IP
python ipchanger.py proxy-off                        # Turn the Windows proxy off
python ipchanger.py --help                           # Every command
```

## How it works

```text
Your apps -> Windows proxy -> HTTP bridge :8118 -> Tor SOCKS5 :9050 -> Entry -> Middle -> Exit -> Internet
```

| Path | Purpose |
| --- | --- |
| `ui/` | Interface, in plain HTML, CSS and JavaScript |
| `src-tauri/` | Native window, built with Tauri 2 |
| `daemon.py` | Background service and local API on `127.0.0.1:48123` |
| `tor_manager.py` | Downloads, starts and stops Tor |
| `http_proxy_bridge.py` | Passes HTTP proxy traffic to Tor's SOCKS5 port |
| `ipchanger.py` | Command line tool and shared functions |
| `chrome_extension/` | Optional Chrome proxy switch |
| `app.py` | Older Tkinter interface |

Settings live in `config.json`, which is created on first run. It holds your home IP and any proxy passwords, so it is ignored by Git.

## Limits

- **This is not a VPN.** Only apps that follow the Windows proxy settings are covered. Others keep using your real IP, and so does UDP traffic.
- **A new IP is not full anonymity.** Cookies, logins, browser fingerprints and GPS permission can still identify you. For strong anonymity, use [Tor Browser](https://www.torproject.org/download/).
- **The home IP warning needs an exact match.** Many providers change IPv6 addresses often, so save your home IP again when it changes.
- **Some sites block Tor** or ask for extra checks.
- **IP lookups use outside services:** `ipwho.is`, with `ipapi.co` and `ipify.org` as backups.

## Troubleshooting

**No internet after a restart or crash.** The Windows proxy is still on. Press **Reset Windows proxy** in the app, or run `python ipchanger.py proxy-off`.

**Chrome still shows the old IP.** Press **Restart Chrome**. It closes every Chrome window right away, so save your work first.

**Rotate gives the same IP.** Tor limits how often it builds new routes. Wait about 10 seconds and try again.

**Could not connect.** Open **Activity** at the bottom of the window to see Tor's messages. A country with few exit relays can fail, so try **Any country**.

**Background service is not running.** Check that `python --version` works in a terminal, then reopen the app.
