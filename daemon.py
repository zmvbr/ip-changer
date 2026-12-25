#!/usr/bin/env python3
"""
IP Changer Background Daemon & Local Web UI Server

Runs detached in the background on http://127.0.0.1:48123 so closing the
desktop app window does NOT disconnect Tor or revert your IP. Your IP stays
changed until you click DISABLE/DISCONNECT or shut down Windows.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

import http_proxy_bridge
import ipchanger
import tor_manager

BASE_DIR = Path(__file__).resolve().parent
UI_DIR = BASE_DIR / "ui"
API_HOST = "127.0.0.1"
API_PORT = 48123

COUNTRY_LIST = [
    {"code": "", "name": "Any (Auto)"},
    {"code": "SG", "name": "Singapore"},
    {"code": "US", "name": "United States"},
    {"code": "JP", "name": "Japan"},
    {"code": "DE", "name": "Germany"},
    {"code": "NL", "name": "Netherlands"},
    {"code": "GB", "name": "United Kingdom"},
    {"code": "CH", "name": "Switzerland"},
    {"code": "CA", "name": "Canada"},
    {"code": "AU", "name": "Australia"},
    {"code": "FR", "name": "France"},
    {"code": "SE", "name": "Sweden"},
    {"code": "FI", "name": "Finland"},
    {"code": "NO", "name": "Norway"},
    {"code": "IS", "name": "Iceland"},
    {"code": "KR", "name": "South Korea"},
    {"code": "HK", "name": "Hong Kong"},
    {"code": "RO", "name": "Romania"},
]


class DaemonState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.cfg = ipchanger.load_config()
        self.tor = tor_manager.TorProcess()
        tor_cfg = self.cfg.get("tor", {})
        self.bridge = http_proxy_bridge.HttpToSocks5Bridge(
            listen_host="127.0.0.1",
            listen_port=8118,
            socks_host=tor_cfg.get("socks_host", "127.0.0.1"),
            socks_port=int(tor_cfg.get("socks_port", 9050)),
        )
        self.mode = "offline"  # offline | downloading | connecting | connected | error
        self.progress = 0.0
        self.progress_label = "Idle — Ready to protect"
        self.connected = False
        self.proxy_enabled = False
        self.busy = False
        self.last_ip: Optional[Dict[str, str]] = None
        self.last_ip_via_tor = False
        self.logs: List[Dict[str, str]] = []
        self.auto_rotate_enabled = False
        self.auto_rotate_minutes = 5
        self._auto_stop = threading.Event()
        self._auto_thread: Optional[threading.Thread] = None

        self.add_log("Background daemon online (persists when window closes).")
        # Async initial direct IP lookup
        threading.Thread(target=self.check_ip, daemon=True).start()

    def add_log(self, msg: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        with self.lock:
            self.logs.append({"time": stamp, "msg": msg})
            if len(self.logs) > 120:
                self.logs = self.logs[-120:]

    def set_progress(self, pct: float, label: str) -> None:
        with self.lock:
            self.progress = round(max(0.0, min(100.0, pct)), 1)
            self.progress_label = label

    def _socks_url(self) -> str:
        tor_cfg = self.cfg.get("tor", {})
        host = tor_cfg.get("socks_host", "127.0.0.1")
        port = int(tor_cfg.get("socks_port", 9050))
        return f"socks5h://{host}:{port}"

    def snapshot(self) -> Dict[str, Any]:
        with self.lock:
            tor_installed = tor_manager.find_tor_exe() is not None
            return {
                "mode": self.mode,
                "connected": self.connected,
                "busy": self.busy,
                "progress": self.progress,
                "progress_label": self.progress_label,
                "proxy_enabled": self.proxy_enabled,
                "tor_installed": tor_installed,
                "bridge_running": self.bridge.is_running(),
                "bridge_port": self.bridge.listen_port,
                "socks_port": int(self.cfg.get("tor", {}).get("socks_port", 9050)),
                "target_country": self.cfg.get("target_country") or "",
                "home_ip": self.cfg.get("home_ip"),
                "ip_info": self.last_ip,
                "ip_via_tor": self.last_ip_via_tor,
                "auto_rotate_enabled": self.auto_rotate_enabled,
                "auto_rotate_minutes": self.auto_rotate_minutes,
                "countries": COUNTRY_LIST,
                "logs": self.logs[-40:],
            }

    def check_ip(self) -> Dict[str, Any]:
        via_tor = self.connected or ipchanger.tor_is_listening(self.cfg)
        proxy_url = self._socks_url() if via_tor else None
        try:
            info = ipchanger.fetch_ip_info(proxy_url=proxy_url, timeout=15)
            with self.lock:
                self.last_ip = info
                self.last_ip_via_tor = via_tor
            self.add_log(f"IP ({'Tor' if via_tor else 'Direct'}): {info['ip']} — {ipchanger.format_location(info)}")
            return {"ok": True, "ip_info": info, "via_tor": via_tor}
        except RuntimeError as exc:
            self.add_log(f"IP check failed: {exc}")
            return {"ok": False, "error": str(exc)}

    def save_home_ip(self) -> Dict[str, Any]:
        try:
            info = ipchanger.fetch_ip_info(proxy_url=None, timeout=10)
            with self.lock:
                self.cfg["home_ip"] = info["ip"]
                ipchanger.save_config(self.cfg)
                if not self.connected:
                    self.last_ip = info
                    self.last_ip_via_tor = False
            self.add_log(f"Saved home IP: {info['ip']} ({ipchanger.format_location(info)})")
            return {"ok": True, "home_ip": info["ip"]}
        except Exception as exc:
            self.add_log(f"Failed to save home IP: {exc}")
            return {"ok": False, "error": str(exc)}

    def start_connect(self, country: Optional[str] = None, enable_proxy: bool = True) -> None:
        with self.lock:
            if self.busy:
                return
            self.busy = True
            if country is not None:
                self.cfg["target_country"] = country.upper() or None
                ipchanger.save_config(self.cfg)

        def worker() -> None:
            tor_cfg = self.cfg.get("tor", {})
            socks_port = int(tor_cfg.get("socks_port", 9050))
            control_port = int(tor_cfg.get("control_port", 9051))
            cc = self.cfg.get("target_country") or None
            try:
                tor_exe = tor_manager.find_tor_exe()
                if not tor_exe:
                    with self.lock:
                        self.mode = "downloading"
                    self.add_log("Tor not found — downloading official Tor Expert Bundle...")
                    tor_exe = tor_manager.download_and_install_tor(
                        progress_cb=self.set_progress,
                        log_cb=self.add_log,
                    )

                with self.lock:
                    self.mode = "connecting"
                self.set_progress(5, "Starting Tor daemon...")

                if not self.cfg.get("home_ip"):
                    try:
                        direct = ipchanger.fetch_ip_info(timeout=8)
                        with self.lock:
                            self.cfg["home_ip"] = direct["ip"]
                            ipchanger.save_config(self.cfg)
                        self.add_log(f"Auto-saved home IP: {direct['ip']}")
                    except Exception:
                        pass

                torrc_path = tor_manager.write_runtime_torrc(
                    country_code=cc,
                    socks_port=socks_port,
                    control_port=control_port,
                )
                ready = threading.Event()
                self.tor.start(
                    tor_exe=tor_exe,
                    torrc_path=torrc_path,
                    progress_cb=self.set_progress,
                    log_cb=self.add_log,
                    ready_event=ready,
                )

                waited = 0.0
                while waited < 90.0:
                    if ready.is_set():
                        break
                    if not self.tor.is_running():
                        raise RuntimeError(self.tor.last_error or "Tor exited unexpectedly.")
                    time.sleep(0.5)
                    waited += 0.5

                if not ready.is_set():
                    raise RuntimeError("Tor bootstrap timed out (90s).")

                if enable_proxy:
                    bport = self.bridge.start()
                    ipchanger.set_windows_proxy(True, f"127.0.0.1:{bport}")
                    with self.lock:
                        self.proxy_enabled = True
                    self.add_log(f"System proxy ACTIVE -> 127.0.0.1:{bport} (stays on even if you close this window)")

                with self.lock:
                    self.connected = True
                    self.mode = "connected"
                self.set_progress(100, "Protected — Tor active in background")
                self.check_ip()
            except Exception as exc:
                self.bridge.stop()
                self.tor.stop()
                with self.lock:
                    self.connected = False
                    self.proxy_enabled = False
                    self.mode = "offline"
                self.set_progress(0, f"Error: {exc}")
                self.add_log(f"Connect error: {exc}")
            finally:
                with self.lock:
                    self.busy = False

        threading.Thread(target=worker, daemon=True).start()

    def disconnect(self) -> None:
        self.add_log("Disabling Tor & reverting Windows System Proxy...")
        self.set_auto_rotate(False, self.auto_rotate_minutes)
        self.bridge.stop()
        self.tor.stop()
        ipchanger.set_windows_proxy(False)
        with self.lock:
            self.connected = False
            self.proxy_enabled = False
            self.mode = "offline"
        self.set_progress(0, "Disabled — Direct connection active")
        threading.Thread(target=self.check_ip, daemon=True).start()

    def set_country(self, country_code: str) -> None:
        cc = (country_code or "").upper()
        with self.lock:
            self.cfg["target_country"] = cc or None
            ipchanger.save_config(self.cfg)
        self.add_log(f"Target exit country: {cc or 'Any (Auto)'}")

        if self.connected and ipchanger.tor_control_is_listening(self.cfg):
            def worker() -> None:
                try:
                    cmds = (
                        [f"SETCONF ExitNodes={{{cc.lower()}}} StrictNodes=1", "SIGNAL NEWNYM"]
                        if cc
                        else ["RESETCONF ExitNodes StrictNodes", "SIGNAL NEWNYM"]
                    )
                    ipchanger.tor_control_send(self.cfg, cmds)
                    self.set_progress(55, f"Switching exit to {cc or 'Any'}...")
                    time.sleep(3)
                    self.check_ip()
                    self.set_progress(100, "Protected — Exit country updated")
                except Exception as exc:
                    self.add_log(f"Country switch failed: {exc}")

            threading.Thread(target=worker, daemon=True).start()

    def rotate_ip(self) -> None:
        if not self.connected and not ipchanger.tor_control_is_listening(self.cfg):
            self.start_connect()
            return

        before = self.last_ip["ip"] if self.last_ip else None

        def worker() -> None:
            try:
                self.set_progress(40, "Rotating Tor circuit (NEWNYM)...")
                ipchanger.tor_control_send(self.cfg, ["SIGNAL NEWNYM"])
                time.sleep(3.5)
                res = self.check_ip()
                if res.get("ok"):
                    after = res["ip_info"]["ip"]
                    if before and before != after:
                        self.add_log(f"ROTATED: {before} -> {after}")
                    self.set_progress(100, f"Protected — IP: {after}")
            except Exception as exc:
                self.add_log(f"Rotate failed: {exc}")

        threading.Thread(target=worker, daemon=True).start()

    def set_auto_rotate(self, enabled: bool, minutes: int) -> None:
        mins = max(1, min(120, int(minutes or 5)))
        with self.lock:
            self.auto_rotate_enabled = bool(enabled)
            self.auto_rotate_minutes = mins
        self._auto_stop.set()
        if enabled:
            self._auto_stop = threading.Event()
            stop_ev = self._auto_stop

            def loop() -> None:
                while not stop_ev.wait(mins * 60):
                    if self.connected and self.auto_rotate_enabled:
                        self.add_log(f"Auto-rotate timer ({mins}m) fired.")
                        self.rotate_ip()

            self._auto_thread = threading.Thread(target=loop, daemon=True)
            self._auto_thread.start()
            self.add_log(f"Auto-rotate ENABLED (every {mins} min).")
        else:
            self.add_log("Auto-rotate DISABLED.")

    def restart_chrome(self) -> Dict[str, Any]:
        candidates = [
            shutil.which("chrome"),
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        ]
        chrome = next((c for c in candidates if c and Path(c).is_file()), None)
        if not chrome:
            return {"ok": False, "error": "Google Chrome not found."}

        def worker() -> None:
            self.add_log("Restarting regular Chrome to flush old QUIC/sockets...")
            try:
                subprocess.run(
                    ["taskkill", "/IM", "chrome.exe", "/F"],
                    capture_output=True,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
            except Exception:
                pass
            time.sleep(1.0)
            subprocess.Popen([chrome, "--restore-last-session"])
            self.add_log("Chrome restarted cleanly with previous tabs.")

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True}

    def open_extension_folder(self) -> Dict[str, Any]:
        ext_dir = BASE_DIR / "chrome_extension"
        ext_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(ext_dir))  # type: ignore[attr-defined]
            self.add_log("Opened chrome_extension folder.")
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def reset_proxy(self) -> Dict[str, Any]:
        ipchanger.set_windows_proxy(False)
        with self.lock:
            self.proxy_enabled = False
        self.add_log("Windows System Proxy RESET (disabled).")
        return {"ok": True}


STATE: Optional[DaemonState] = None

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".json": "application/json",
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        pass

    def _send_json(self, data: Any, status: int = 200) -> None:
        raw = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            return {}

    def do_GET(self) -> None:
        assert STATE is not None
        path = urllib.parse.urlparse(self.path).path

        if path == "/api/state":
            self._send_json(STATE.snapshot())
            return

        if path == "/api/ping":
            self._send_json({"ok": True, "service": "ip-changer-daemon"})
            return

        # Serve static UI files
        rel = "index.html" if path == "/" else path.lstrip("/")
        target = (UI_DIR / rel).resolve()
        if not str(target).startswith(str(UI_DIR.resolve())) or not target.is_file():
            self.send_response(404)
            self.end_headers()
            return
        ext = target.suffix.lower()
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", MIME_TYPES.get(ext, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        assert STATE is not None
        path = urllib.parse.urlparse(self.path).path
        body = self._read_json()

        if path == "/api/connect":
            STATE.start_connect(
                country=body.get("country"),
                enable_proxy=bool(body.get("enable_proxy", True)),
            )
            self._send_json({"ok": True})
        elif path == "/api/disconnect":
            STATE.disconnect()
            self._send_json({"ok": True})
        elif path == "/api/rotate":
            STATE.rotate_ip()
            self._send_json({"ok": True})
        elif path == "/api/country":
            STATE.set_country(str(body.get("country", "")))
            self._send_json({"ok": True})
        elif path == "/api/check-ip":
            threading.Thread(target=STATE.check_ip, daemon=True).start()
            self._send_json({"ok": True})
        elif path == "/api/save-home":
            self._send_json(STATE.save_home_ip())
        elif path == "/api/auto-rotate":
            STATE.set_auto_rotate(bool(body.get("enabled", False)), int(body.get("minutes", 5)))
            self._send_json({"ok": True})
        elif path == "/api/restart-chrome":
            self._send_json(STATE.restart_chrome())
        elif path == "/api/open-ext":
            self._send_json(STATE.open_extension_folder())
        elif path == "/api/reset-proxy":
            self._send_json(STATE.reset_proxy())
        else:
            self._send_json({"ok": False, "error": "Unknown endpoint"}, status=404)


def main() -> int:
    global STATE
    # pythonw.exe sets stdout/stderr to None; redirect safely so no library crashes
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    try:
        server = ThreadingHTTPServer((API_HOST, API_PORT), Handler)
    except OSError:
        # Daemon is already running on 48123!
        return 0

    STATE = DaemonState()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
