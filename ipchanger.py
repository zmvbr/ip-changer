#!/usr/bin/env python3
"""
IP Changer CLI — User-Friendly Privacy & Location Switcher

A zero-dependency Python 3 CLI for checking your public IP, picking target
exit locations, managing proxy/VPN/Tor backends, and verifying that your
public IP actually changes.

Backends supported:
  1. Tor (SOCKS5 + ControlPort SETCONF ExitNodes / SIGNAL NEWNYM)
  2. Custom HTTP / HTTPS / SOCKS5 proxy profiles
  3. Optional VPN CLI hooks (Mullvad, WireGuard, OpenVPN, Proton VPN, etc.)

Note: Changing your public IP requires routing traffic through a VPN, Tor,
or proxy server. It does not spoof device GPS / browser Geolocation APIs.
"""

from __future__ import annotations

import argparse
import base64
import http.client
import json
import os
import platform
import shlex
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
EXAMPLE_CONFIG_PATH = BASE_DIR / "config.example.json"
GENERATED_TORRC_PATH = BASE_DIR / "torrc.ipchanger"

COMMON_COUNTRIES: Dict[str, str] = {
    "US": "United States",
    "GB": "United Kingdom",
    "DE": "Germany",
    "NL": "Netherlands",
    "CH": "Switzerland",
    "SE": "Sweden",
    "FR": "France",
    "CA": "Canada",
    "JP": "Japan",
    "SG": "Singapore",
    "AU": "Australia",
    "FI": "Finland",
    "NO": "Norway",
    "IS": "Iceland",
    "RO": "Romania",
    "ID": "Indonesia",
    "MY": "Malaysia",
    "KR": "South Korea",
    "HK": "Hong Kong",
    "BR": "Brazil",
}

COUNTRY_ALIASES: Dict[str, str] = {
    "uk": "GB",
    "england": "GB",
    "britain": "GB",
    "usa": "US",
    "america": "US",
    "united states": "US",
    "united kingdom": "GB",
    "holland": "NL",
    "korea": "KR",
    "south korea": "KR",
    "sing": "SG",
    "sgp": "SG",
    "jpn": "JP",
    "ger": "DE",
    "deu": "DE",
    "indo": "ID",
}

IP_ENDPOINTS = [
    ("https://ipwho.is/", "ipwho"),
    ("https://ipapi.co/json/", "ipapi"),
    ("https://api.ipify.org?format=json", "ipify"),
]


class Color:
    ENABLED = bool(
        sys.stdout is not None
        and hasattr(sys.stdout, "isatty")
        and sys.stdout.isatty()
        and os.environ.get("NO_COLOR") is None
    )

    @staticmethod
    def _wrap(code: str, text: str) -> str:
        if not Color.ENABLED:
            return text
        return f"\033[{code}m{text}\033[0m"

    @classmethod
    def cyan(cls, text: str) -> str:
        return cls._wrap("96", text)

    @classmethod
    def green(cls, text: str) -> str:
        return cls._wrap("92", text)

    @classmethod
    def yellow(cls, text: str) -> str:
        return cls._wrap("93", text)

    @classmethod
    def red(cls, text: str) -> str:
        return cls._wrap("91", text)

    @classmethod
    def bold(cls, text: str) -> str:
        return cls._wrap("1", text)

    @classmethod
    def dim(cls, text: str) -> str:
        return cls._wrap("2", text)


def enable_windows_ansi() -> None:
    if platform.system() == "Windows":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
            mode = ctypes.c_ulong()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                kernel32.SetConsoleMode(handle, mode.value | 0x0004)
        except Exception:
            Color.ENABLED = False


def default_config() -> Dict[str, Any]:
    if EXAMPLE_CONFIG_PATH.exists():
        try:
            cfg = json.loads(EXAMPLE_CONFIG_PATH.read_text(encoding="utf-8"))
            cfg.setdefault("tor", {})
            cfg.setdefault("vpn_hook", {})
            cfg.setdefault("profiles", [])
            return cfg
        except Exception:
            pass
    return {
        "tor": {
            "socks_host": "127.0.0.1",
            "socks_port": 9050,
            "control_host": "127.0.0.1",
            "control_port": 9051,
            "control_password": "",
        },
        "vpn_hook": {
            "enabled": False,
            "connect_command": "",
            "disconnect_command": "",
        },
        "active_profile": None,
        "home_ip": None,
        "target_country": None,
        "profiles": [],
    }


def load_config() -> Dict[str, Any]:
    if not CONFIG_PATH.exists():
        cfg = default_config()
        save_config(cfg)
        return cfg
    try:
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(Color.red(f"[!] Failed to parse {CONFIG_PATH}: {exc}"))
        sys.exit(1)
    cfg.setdefault("tor", {"socks_host": "127.0.0.1", "socks_port": 9050, "control_host": "127.0.0.1", "control_port": 9051, "control_password": ""})
    cfg.setdefault("vpn_hook", {"enabled": False, "connect_command": "", "disconnect_command": ""})
    cfg.setdefault("profiles", [])
    return cfg


def save_config(cfg: Dict[str, Any]) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")


def build_proxy_url(profile: Dict[str, Any]) -> str:
    ptype = profile.get("type", "http").lower()
    host = profile["host"]
    port = profile["port"]
    user = profile.get("username", "")
    pwd = profile.get("password", "")
    auth = f"{urllib.parse.quote(user, safe='')}:{urllib.parse.quote(pwd, safe='')}@" if user else ""
    return f"{ptype}://{auth}{host}:{port}"


def is_example_profile(profile: Dict[str, Any]) -> bool:
    name = str(profile.get("name", "")).lower()
    return name.endswith("-example")


def resolve_country_input(raw: str) -> Optional[str]:
    """Resolve 'SG', 'sg', 'Singapore', 'uk', 'united states', etc. to a 2-letter ISO code."""
    cleaned = raw.strip().lower()
    if not cleaned:
        return None
    if cleaned in COUNTRY_ALIASES:
        return COUNTRY_ALIASES[cleaned]
    if len(cleaned) == 2 and cleaned.isalpha():
        return cleaned.upper()
    for code, name in COMMON_COUNTRIES.items():
        if name.lower() == cleaned:
            return code
    for code, name in COMMON_COUNTRIES.items():
        if name.lower().startswith(cleaned):
            return code
    return None


def _socks5_connect(
    proxy_host: str,
    proxy_port: int,
    target_host: str,
    target_port: int,
    username: str = "",
    password: str = "",
    timeout: int = 10,
) -> socket.socket:
    """Zero-dependency SOCKS5 client with remote DNS resolution (socks5h)."""
    sock = socket.create_connection((proxy_host, proxy_port), timeout=timeout)
    sock.settimeout(timeout)
    try:
        if username or password:
            sock.sendall(b"\x05\x02\x00\x02")
        else:
            sock.sendall(b"\x05\x01\x00")
        resp = sock.recv(2)
        if len(resp) < 2 or resp[0] != 0x05:
            raise OSError("Invalid SOCKS5 greeting response")
        method = resp[1]
        if method == 0x02:
            u_bytes = username.encode("utf-8")
            p_bytes = password.encode("utf-8")
            sock.sendall(bytes([0x01, len(u_bytes)]) + u_bytes + bytes([len(p_bytes)]) + p_bytes)
            auth_resp = sock.recv(2)
            if len(auth_resp) < 2 or auth_resp[1] != 0x00:
                raise OSError("SOCKS5 authentication failed")
        elif method != 0x00:
            raise OSError(f"SOCKS5 proxy rejected auth methods (code {method})")

        host_bytes = target_host.encode("utf-8")
        req = b"\x05\x01\x00\x03" + bytes([len(host_bytes)]) + host_bytes + struct.pack("!H", target_port)
        sock.sendall(req)

        hdr = sock.recv(4)
        if len(hdr) < 4 or hdr[0] != 0x05:
            raise OSError("Invalid SOCKS5 connect response")
        if hdr[1] != 0x00:
            raise OSError(f"SOCKS5 connect failed with reply code {hdr[1]}")
        atyp = hdr[3]
        if atyp == 0x01:
            sock.recv(4 + 2)
        elif atyp == 0x03:
            domain_len = sock.recv(1)[0]
            sock.recv(domain_len + 2)
        elif atyp == 0x04:
            sock.recv(16 + 2)
        return sock
    except Exception:
        sock.close()
        raise


def _http_get_via_socks5(url: str, proxy_url: str, timeout: int = 10) -> bytes:
    parsed_proxy = urllib.parse.urlparse(proxy_url)
    parsed_target = urllib.parse.urlparse(url)
    scheme = parsed_target.scheme.lower()
    target_host = parsed_target.hostname or ""
    target_port = parsed_target.port or (443 if scheme == "https" else 80)
    path = parsed_target.path or "/"
    if parsed_target.query:
        path = f"{path}?{parsed_target.query}"

    proxy_host = parsed_proxy.hostname or "127.0.0.1"
    proxy_port = parsed_proxy.port or 1080
    username = urllib.parse.unquote(parsed_proxy.username or "")
    password = urllib.parse.unquote(parsed_proxy.password or "")

    raw_sock = _socks5_connect(proxy_host, proxy_port, target_host, target_port, username, password, timeout=timeout)
    try:
        conn_sock: socket.socket = raw_sock
        if scheme == "https":
            ctx = ssl.create_default_context()
            conn_sock = ctx.wrap_socket(raw_sock, server_hostname=target_host)

        conn = http.client.HTTPConnection(target_host, target_port, timeout=timeout)
        conn.sock = conn_sock
        conn.request("GET", path, headers={"Host": target_host, "User-Agent": "IPChangerCLI/2.0", "Connection": "close"})
        resp = conn.getresponse()
        body = resp.read()
        if resp.status >= 400:
            raise OSError(f"HTTP {resp.status} from {target_host}")
        return body
    finally:
        try:
            raw_sock.close()
        except Exception:
            pass


def _parse_ip_response(data: Dict[str, Any], kind: str) -> Optional[Dict[str, str]]:
    if kind == "ipwho":
        if not data.get("success", True):
            return None
        return {
            "ip": str(data.get("ip", "unknown")),
            "country": str(data.get("country", "unknown")),
            "country_code": str(data.get("country_code", "")).upper(),
            "region": str(data.get("region", "")),
            "city": str(data.get("city", "")),
            "isp": str(data.get("connection", {}).get("isp", "")),
            "timezone": str(data.get("timezone", {}).get("id", "")),
        }
    if kind == "ipapi":
        return {
            "ip": str(data.get("ip", "unknown")),
            "country": str(data.get("country_name", "unknown")),
            "country_code": str(data.get("country_code", "")).upper(),
            "region": str(data.get("region", "")),
            "city": str(data.get("city", "")),
            "isp": str(data.get("org", "")),
            "timezone": str(data.get("timezone", "")),
        }
    if kind == "ipify":
        return {
            "ip": str(data.get("ip", "unknown")),
            "country": "unknown",
            "country_code": "",
            "region": "",
            "city": "",
            "isp": "",
            "timezone": "",
        }
    return None


def fetch_ip_info(proxy_url: Optional[str] = None, timeout: int = 10, endpoints: Optional[List[Tuple[str, str]]] = None) -> Dict[str, str]:
    target_endpoints = endpoints or IP_ENDPOINTS
    last_err = None

    for url, kind in target_endpoints:
        try:
            if proxy_url and proxy_url.lower().startswith(("socks5://", "socks5h://")):
                raw = _http_get_via_socks5(url, proxy_url, timeout=timeout)
            else:
                handlers = []
                if proxy_url and proxy_url.lower().startswith(("http://", "https://")):
                    handlers.append(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
                opener = urllib.request.build_opener(*handlers)
                opener.addheaders = [("User-Agent", "IPChangerCLI/2.0")]
                with opener.open(url, timeout=timeout) as resp:
                    raw = resp.read()
            data = json.loads(raw.decode("utf-8", errors="replace"))
            parsed = _parse_ip_response(data, kind)
            if parsed is None:
                last_err = data.get("message", f"{kind} lookup failed")
                continue
            return parsed
        except (urllib.error.URLError, socket.timeout, json.JSONDecodeError, OSError, ssl.SSLError) as exc:
            last_err = str(exc)

    raise RuntimeError(f"Could not determine public IP ({last_err})")


def format_location(info: Dict[str, str]) -> str:
    loc_parts = [p for p in (info.get("city"), info.get("region"), info.get("country")) if p and p != "unknown"]
    location = ", ".join(loc_parts) if loc_parts else "Unknown"
    code = f" [{info['country_code']}]" if info.get("country_code") else ""
    return f"{location}{code}"


def print_banner() -> None:
    banner = r"""
 ___ ____     ____ _   _    _    _   _  ____ _____ ____
|_ _|  _ \   / ___| | | |  / \  | \ | |/ ___| ____|  _ \
 | || |_) | | |   | |_| | / _ \ |  \| | |  _|  _| | |_) |
 | ||  __/  | |___|  _  |/ ___ \| |\  | |_| | |___|  _ <
|___|_|      \____|_| |_/_/   \_\_| \_|\____|_____|_| \_\
"""
    print(Color.cyan(banner.strip("\n")))
    print(Color.dim("  User-Friendly CLI IP & Location Switcher (Tor / Proxy / VPN Hook)"))
    print()


def print_ip_card(info: Dict[str, str], label: str = "Current Public IP") -> None:
    print(Color.bold(f"  {label}"))
    print(f"    IP Address : {Color.green(info['ip'])}")
    print(f"    Location   : {Color.cyan(format_location(info))}")
    if info.get("isp"):
        print(f"    ISP / Org  : {info['isp']}")
    if info.get("timezone"):
        print(f"    Timezone   : {info['timezone']}")


def print_ip_diff(before: Optional[Dict[str, str]], after: Dict[str, str]) -> None:
    print()
    if before and before["ip"] != after["ip"]:
        print(Color.green("  [SUCCESS] Your public IP changed!"))
        print(f"    Before : {before['ip']} ({format_location(before)})")
        print(f"    After  : {Color.green(after['ip'])} ({Color.cyan(format_location(after))})")
    elif before:
        print(Color.yellow("  [!] Your public IP did NOT change."))
        print(f"    Still  : {after['ip']} ({format_location(after)})")
    else:
        print_ip_card(after, label="Current Verified IP")


def tcp_ping(host: str, port: int, timeout: float = 2.0) -> Tuple[bool, float]:
    start = time.perf_counter()
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True, (time.perf_counter() - start) * 1000.0
    except OSError:
        return False, 0.0


def tor_is_listening(cfg: Dict[str, Any]) -> bool:
    tor = cfg.get("tor", {})
    ok, _ = tcp_ping(tor.get("socks_host", "127.0.0.1"), int(tor.get("socks_port", 9050)), timeout=1.5)
    return ok


def tor_control_is_listening(cfg: Dict[str, Any]) -> bool:
    tor = cfg.get("tor", {})
    ok, _ = tcp_ping(tor.get("control_host", "127.0.0.1"), int(tor.get("control_port", 9051)), timeout=1.5)
    return ok


def tor_control_send(cfg: Dict[str, Any], commands: List[str], timeout: int = 8) -> List[str]:
    tor = cfg.get("tor", {})
    host = tor.get("control_host", "127.0.0.1")
    port = int(tor.get("control_port", 9051))
    password = tor.get("control_password", "")

    responses: List[str] = []
    with socket.create_connection((host, port), timeout=timeout) as sock:
        f = sock.makefile("rwb")

        def send_cmd(cmd: str) -> str:
            f.write((cmd + "\r\n").encode("utf-8"))
            f.flush()
            lines = []
            while True:
                line = f.readline().decode("utf-8", errors="replace").strip()
                if not line:
                    break
                lines.append(line)
                if len(line) >= 4 and line[3] == " ":
                    break
            return " | ".join(lines)

        auth_cmd = f'AUTHENTICATE "{password}"' if password else "AUTHENTICATE"
        auth_resp = send_cmd(auth_cmd)
        if not auth_resp.startswith("250"):
            raise RuntimeError(f"Tor ControlPort auth failed: {auth_resp}")

        for cmd in commands:
            resp = send_cmd(cmd)
            if not resp.startswith("250"):
                raise RuntimeError(f"Tor command `{cmd}` failed: {resp}")
            responses.append(resp)

        try:
            send_cmd("QUIT")
        except Exception:
            pass

    return responses


def get_active_profile(cfg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    name = cfg.get("active_profile")
    if not name:
        return None
    for p in cfg.get("profiles", []):
        if p.get("name") == name:
            return p
    return None


def get_active_proxy_url(cfg: Dict[str, Any], override: Optional[str] = None) -> Optional[str]:
    if override:
        return override
    profile = get_active_profile(cfg)
    if profile:
        return build_proxy_url(profile)
    if tor_is_listening(cfg):
        tor = cfg.get("tor", {})
        return f"socks5h://{tor.get('socks_host', '127.0.0.1')}:{tor.get('socks_port', 9050)}"
    return None


def has_working_backend(cfg: Dict[str, Any]) -> Tuple[bool, str]:
    if tor_is_listening(cfg):
        return True, "Tor SOCKS5"
    profile = get_active_profile(cfg)
    if profile:
        ok, _ = tcp_ping(profile["host"], int(profile["port"]), timeout=1.5)
        if ok:
            return True, f"Proxy ({profile['name']})"
        return False, f"Proxy '{profile['name']}' is unreachable ({profile['host']}:{profile['port']})"
    if cfg.get("vpn_hook", {}).get("enabled") and cfg.get("vpn_hook", {}).get("connect_command", "").strip():
        return True, "VPN CLI Hook"
    return False, "No active backend (Tor, reachable Proxy, or VPN hook)"


def detect_installed_tools() -> Dict[str, Optional[str]]:
    tools = ["tor", "mullvad", "wireguard", "wg", "openvpn", "protonvpn-cli", "winget", "choco", "curl"]
    return {t: shutil.which(t) for t in tools}


def set_windows_proxy(enable: bool, host_port: Optional[str] = None) -> None:
    if platform.system() != "Windows":
        print(Color.yellow("[!] System proxy toggle is implemented for Windows only."))
        if enable and host_port:
            print(f"    Run in shell: export HTTP_PROXY=http://{host_port} HTTPS_PROXY=http://{host_port}")
        else:
            print("    Run in shell: unset HTTP_PROXY HTTPS_PROXY")
        return

    import winreg

    reg_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_SET_VALUE) as key:
        if enable and host_port:
            # Explicit http= and https= mapping makes Chromium route both reliably
            if "=" in host_port:
                proxy_val = host_port
            else:
                proxy_val = f"http={host_port};https={host_port}"
            winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, proxy_val)
            winreg.SetValueEx(
                key,
                "ProxyOverride",
                0,
                winreg.REG_SZ,
                "localhost;127.*;10.*;172.16.*;192.168.*;<local>",
            )
            winreg.SetValueEx(key, "AutoDetect", 0, winreg.REG_DWORD, 0)
            try:
                winreg.DeleteValue(key, "AutoConfigURL")
            except FileNotFoundError:
                pass
        else:
            winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)

    try:
        import ctypes

        wininet = ctypes.windll.wininet
        wininet.InternetSetOptionW(0, 39, 0, 0)  # INTERNET_OPTION_SETTINGS_CHANGED
        wininet.InternetSetOptionW(0, 37, 0, 0)  # INTERNET_OPTION_REFRESH

        # Broadcast WM_SETTINGCHANGE so running browsers refresh immediately
        user32 = ctypes.windll.user32
        result = ctypes.c_ulong()
        user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Internet Settings", 0x0002, 1000, ctypes.byref(result))
    except Exception:
        pass


def get_windows_proxy_status() -> Tuple[bool, str]:
    if platform.system() != "Windows":
        return False, ""
    try:
        import winreg

        reg_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path, 0, winreg.KEY_READ) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            try:
                server, _ = winreg.QueryValueEx(key, "ProxyServer")
            except FileNotFoundError:
                server = ""
            return bool(enabled), str(server)
    except Exception:
        return False, ""


def run_vpn_hook(cfg: Dict[str, Any], action: str, country: Optional[str] = None) -> bool:
    hook = cfg.get("vpn_hook", {})
    if not hook.get("enabled"):
        return False
    cmd_template = hook.get(f"{action}_command", "").strip()
    if not cmd_template:
        return False

    cmd_str = cmd_template.replace("{country}", (country or "").lower())
    cmd_str = cmd_str.replace("{COUNTRY}", (country or "").upper())
    print(Color.dim(f"[*] Running VPN hook: {cmd_str}"))
    res = subprocess.run(shlex.split(cmd_str, posix=platform.system() != "Windows"), check=False)
    if res.returncode != 0:
        raise RuntimeError(f"VPN hook exited with code {res.returncode}")
    return True


def print_no_backend_help() -> None:
    print(Color.yellow("\n  Why your IP didn't change yet:"))
    print("    No routing backend is running. A CLI cannot change your public IP")
    print("    without sending traffic through Tor, a Proxy server, or a VPN.")
    print()
    print(Color.bold("  Quickest ways to fix it:"))
    print(f"    1. Run the guided wizard : {Color.cyan('python ipchanger.py setup')}")
    print(f"    2. Check system health   : {Color.cyan('python ipchanger.py doctor')}")
    print(f"    3. Add your proxy server : {Color.cyan('python ipchanger.py add-profile')}")


def write_torrc_file(cfg: Dict[str, Any], country: Optional[str] = None) -> Path:
    tor = cfg.get("tor", {})
    lines = [
        "# Generated by IP Changer CLI",
        f"SocksPort {tor.get('socks_port', 9050)}",
        f"ControlPort {tor.get('control_port', 9051)}",
        "CookieAuthentication 0",
    ]
    if country:
        lines.append(f"ExitNodes {{{country.lower()}}}")
        lines.append("StrictNodes 1")
    GENERATED_TORRC_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return GENERATED_TORRC_PATH


def cmd_status(args: argparse.Namespace) -> int:
    cfg = load_config()
    profile = get_active_profile(cfg)
    proxy_url = get_active_proxy_url(cfg, override=args.proxy)
    win_enabled, win_server = get_windows_proxy_status()
    tor_ok = tor_is_listening(cfg)
    tor_ctrl_ok = tor_control_is_listening(cfg)
    backend_ok, backend_msg = has_working_backend(cfg)

    print(Color.bold("=== IP Changer Status ==="))
    print(f"  Config file    : {CONFIG_PATH}")
    print(f"  Backend health : {Color.green(backend_msg) if backend_ok else Color.yellow(backend_msg)}")
    print(f"  Target country : {cfg.get('target_country') or 'Any'}")
    print(f"  Active profile : {cfg.get('active_profile') or 'None'}")
    print(f"  Tor SOCKS port : {Color.green('ONLINE') if tor_ok else Color.dim('OFFLINE')} ({cfg['tor']['socks_host']}:{cfg['tor']['socks_port']})")
    print(f"  Tor Control    : {Color.green('ONLINE') if tor_ctrl_ok else Color.dim('OFFLINE')} ({cfg['tor']['control_host']}:{cfg['tor']['control_port']})")
    print(f"  VPN hook       : {Color.green('ENABLED') if cfg.get('vpn_hook', {}).get('enabled') else Color.dim('DISABLED')}")
    if platform.system() == "Windows":
        win_text = f"ON ({win_server})" if win_enabled else "OFF"
        print(f"  Windows proxy  : {Color.green(win_text) if win_enabled else Color.dim(win_text)}")
    print()

    try:
        info = fetch_ip_info(proxy_url=proxy_url)
        label = f"Public IP (via {proxy_url})" if proxy_url else "Current Public IP (DIRECT / no proxy)"
        print_ip_card(info, label=label)

        home_ip = cfg.get("home_ip")
        if home_ip:
            if info["ip"] == home_ip:
                print(Color.yellow("\n  [!] Warning: Current IP matches your saved home IP."))
            else:
                print(Color.green("\n  [OK] Current IP differs from your saved home IP."))

        target = cfg.get("target_country")
        if target and info.get("country_code") and info["country_code"] != target.upper():
            print(Color.yellow(f"  [!] Country mismatch: got {info['country_code']}, target is {target.upper()}"))
            if not backend_ok:
                print_no_backend_help()
    except RuntimeError as exc:
        print(Color.red(f"[!] {exc}"))
        return 1
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    cfg = load_config()
    tools = detect_installed_tools()
    print(Color.bold("=== IP Changer Doctor ==="))

    # 1. Python
    print(f"  [OK] Python {platform.python_version()} ({platform.system()})")

    # 2. Config file
    print(f"  [OK] Config loaded: {CONFIG_PATH}")

    # 3. Direct internet IP lookup
    try:
        info = fetch_ip_info()
        print(Color.green(f"  [OK] Internet lookup works -> {info['ip']} ({format_location(info)})"))
    except RuntimeError as exc:
        print(Color.red(f"  [FAIL] Internet lookup failed: {exc}"))

    # 4. Tor
    tor_s = tor_is_listening(cfg)
    tor_c = tor_control_is_listening(cfg)
    print(
        f"  {'[OK]' if tor_s else '[--]'} Tor SOCKS ({cfg['tor']['socks_host']}:{cfg['tor']['socks_port']}): "
        f"{'LISTENING' if tor_s else 'offline'}"
    )
    print(
        f"  {'[OK]' if tor_c else '[--]'} Tor ControlPort ({cfg['tor']['control_host']}:{cfg['tor']['control_port']}): "
        f"{'LISTENING' if tor_c else 'offline'}"
    )

    # 5. Profiles
    real_profiles = [p for p in cfg.get("profiles", []) if not is_example_profile(p)]
    if not real_profiles:
        print(Color.yellow("  [--] No custom proxy profiles added yet (only example templates or empty)."))
    else:
        for p in real_profiles:
            ok, ms = tcp_ping(p["host"], int(p["port"]), timeout=1.5)
            status = Color.green(f"REACHABLE ({ms:.0f} ms)") if ok else Color.red("UNREACHABLE")
            print(f"  [{'OK' if ok else '!!'}] Profile '{p['name']}' ({p['type']}://{p['host']}:{p['port']}): {status}")

    # 6. Installed tools
    print()
    print(Color.bold("  Detected external tools:"))
    for name in ("tor", "mullvad", "wireguard", "openvpn", "protonvpn-cli", "winget"):
        path = tools.get(name)
        if path:
            print(f"    {Color.green('[FOUND]')} {name} -> {path}")
        else:
            print(f"    {Color.dim('[----]')} {name}")

    backend_ok, backend_msg = has_working_backend(cfg)
    print()
    if backend_ok:
        print(Color.green(f"  Summary: Ready to route via {backend_msg}."))
    else:
        print(Color.yellow(f"  Summary: Not ready to change IP yet — {backend_msg}."))
        print_no_backend_help()
    return 0


def cmd_setup(args: argparse.Namespace) -> int:
    cfg = load_config()
    tools = detect_installed_tools()
    print(Color.bold("=== IP Changer Setup Wizard ==="))
    print("  Pick how you want to change your public IP:")
    print("    [1] Generate a Tor config file (free, anonymous, supports country selection)")
    print("    [2] Add your own HTTP / HTTPS / SOCKS5 proxy profile")
    print("    [3] Configure a VPN CLI hook (Mullvad, WireGuard, OpenVPN, etc.)")
    print("    [4] Clear example template profiles from config.json")
    print("    [0] Cancel")

    choice = input(Color.cyan("\n> ")).strip()
    print()

    if choice == "1":
        cc_raw = input("Preferred default country (e.g. SG, US, DE, or Enter for Any): ").strip()
        cc = resolve_country_input(cc_raw) if cc_raw else None
        torrc = write_torrc_file(cfg, country=cc)
        print(Color.green(f"[+] Generated {torrc}"))
        if not tools.get("tor"):
            print(Color.yellow("[!] Tor is not installed yet on this PC."))
            if tools.get("winget"):
                print(f"    Install command : {Color.cyan('winget install --id TorProject.TorBrowser -e')}")
                print("    Or download Tor Expert Bundle from: https://www.torproject.org/download/tor/")
        print(f"    Run Tor with    : {Color.cyan(f'tor -f \"{torrc}\"')}")
        print(f"    Then run        : {Color.cyan('python ipchanger.py status')}")
        return 0

    if choice == "2":
        return cmd_add_profile(
            argparse.Namespace(
                name=None, country=None, city=None, type=None, host=None, port=None, username=None, password=None
            )
        )

    if choice == "3":
        print("  Example for Mullvad CLI: mullvad relay set location {country}")
        cmd = input("Connect command (use {country} placeholder): ").strip()
        disc = input("Disconnect command (optional): ").strip()
        if not cmd:
            print(Color.yellow("[!] Cancelled (empty command)."))
            return 1
        cfg["vpn_hook"] = {"enabled": True, "connect_command": cmd, "disconnect_command": disc}
        save_config(cfg)
        print(Color.green("[+] Saved VPN hook in config.json."))
        return 0

    if choice == "4":
        before = len(cfg.get("profiles", []))
        cfg["profiles"] = [p for p in cfg.get("profiles", []) if not is_example_profile(p)]
        if cfg.get("active_profile") and str(cfg["active_profile"]).endswith("-example"):
            cfg["active_profile"] = None
        save_config(cfg)
        removed = before - len(cfg["profiles"])
        print(Color.green(f"[+] Removed {removed} example profile(s)."))
        return 0

    print(Color.dim("Setup cancelled."))
    return 0


def cmd_save_home(args: argparse.Namespace) -> int:
    cfg = load_config()
    try:
        info = fetch_ip_info()
    except RuntimeError as exc:
        print(Color.red(f"[!] {exc}"))
        return 1
    cfg["home_ip"] = info["ip"]
    save_config(cfg)
    print(Color.green(f"[+] Saved home IP {info['ip']} ({format_location(info)}) for leak detection."))
    return 0


def cmd_locations(args: argparse.Namespace) -> int:
    cfg = load_config()
    print(Color.bold("=== Common Exit Countries (code or name works!) ==="))
    items = list(COMMON_COUNTRIES.items())
    for i in range(0, len(items), 2):
        left_cc, left_name = items[i]
        l_mark = "*" if cfg.get("target_country") == left_cc else " "
        left = f" {Color.green(l_mark)} {Color.cyan(left_cc)}  {left_name:<18}"
        right = ""
        if i + 1 < len(items):
            r_cc, r_name = items[i + 1]
            r_mark = "*" if cfg.get("target_country") == r_cc else " "
            right = f" {Color.green(r_mark)} {Color.cyan(r_cc)}  {r_name}"
        print(f"{left}{right}")

    print()
    print(Color.bold("=== Configured Proxy Profiles ==="))
    profiles = cfg.get("profiles", [])
    if not profiles:
        print(Color.dim("  (none) Add one with: python ipchanger.py add-profile"))
        return 0
    for p in profiles:
        active = Color.green(" [ACTIVE]") if p.get("name") == cfg.get("active_profile") else ""
        ex_tag = Color.yellow(" [EXAMPLE]") if is_example_profile(p) else ""
        city = f", {p['city']}" if p.get("city") else ""
        print(
            f"  {Color.cyan(p['name'])}{active}{ex_tag} — {p.get('country', '??')}{city} "
            f"({p.get('type', 'http')}://{p['host']}:{p['port']})"
        )
    return 0


def cmd_set_location(args: argparse.Namespace) -> int:
    cfg = load_config()
    target = args.location.strip()

    # Check if target matches a saved profile name
    matched_profile = next((p for p in cfg.get("profiles", []) if p["name"].lower() == target.lower()), None)
    if matched_profile:
        before_info = None
        if args.verify:
            try:
                before_info = fetch_ip_info(proxy_url=get_active_proxy_url(cfg))
            except RuntimeError:
                pass

        ok, ms = tcp_ping(matched_profile["host"], int(matched_profile["port"]), timeout=2.0)
        cfg["active_profile"] = matched_profile["name"]
        cfg["target_country"] = matched_profile.get("country", "").upper() or None
        save_config(cfg)
        print(Color.green(f"[+] Switched active profile to '{matched_profile['name']}' ({matched_profile.get('country', '??')})."))

        if not ok:
            print(Color.yellow(f"[!] Warning: {matched_profile['host']}:{matched_profile['port']} is currently unreachable."))
            if is_example_profile(matched_profile):
                print(Color.yellow("    This is an example template profile. Add a real proxy with `python ipchanger.py add-profile`."))
            return 1

        print(Color.dim(f"    Proxy reachable ({ms:.0f} ms)."))
        if args.apply_system_proxy:
            host_port = f"{matched_profile['host']}:{matched_profile['port']}"
            set_windows_proxy(True, host_port)
            print(Color.green(f"[+] Enabled Windows system proxy -> {host_port}"))
        else:
            proxy_url = build_proxy_url(matched_profile)
            print(Color.dim(f"    PowerShell : $env:HTTP_PROXY=\"{proxy_url}\"; $env:HTTPS_PROXY=\"{proxy_url}\""))
            print(Color.dim(f"    System-wide: python ipchanger.py proxy-on"))

        if args.verify:
            try:
                after_info = fetch_ip_info(proxy_url=build_proxy_url(matched_profile))
                print_ip_diff(before_info, after_info)
            except RuntimeError as exc:
                print(Color.red(f"[!] Verification through proxy failed: {exc}"))
                return 1
        return 0

    # Otherwise resolve country code or name
    code = resolve_country_input(target)
    if not code:
        print(Color.red(f"[!] '{target}' is not a saved profile name, country name, or 2-letter ISO code."))
        print(Color.dim("    Examples: SG, Singapore, DE, Germany, US, JP, NL"))
        return 1

    cfg["target_country"] = code
    save_config(cfg)
    country_name = COMMON_COUNTRIES.get(code, code)

    # Try applying to Tor ControlPort if available
    if args.mode in ("auto", "tor") and tor_control_is_listening(cfg):
        before_info = None
        if args.verify:
            try:
                before_info = fetch_ip_info(proxy_url=get_active_proxy_url(cfg))
            except RuntimeError:
                pass
        try:
            tor_control_send(cfg, [f"SETCONF ExitNodes={{{code.lower()}}} StrictNodes=1", "SIGNAL NEWNYM"])
            print(Color.green(f"[+] Updated Tor exit node to {country_name} [{code}] and requested a new circuit."))
            if args.verify and tor_is_listening(cfg):
                time.sleep(2)
                tor = cfg.get("tor", {})
                proxy_url = f"socks5h://{tor.get('socks_host', '127.0.0.1')}:{tor.get('socks_port', 9050)}"
                after_info = fetch_ip_info(proxy_url=proxy_url)
                print_ip_diff(before_info, after_info)
            return 0
        except Exception as exc:
            print(Color.red(f"[!] Tor ControlPort failed: {exc}"))
            if args.mode == "tor":
                return 1

    # Try VPN hook if enabled
    if args.mode in ("auto", "vpn") and cfg.get("vpn_hook", {}).get("enabled"):
        try:
            run_vpn_hook(cfg, "connect", country=code)
            print(Color.green(f"[+] Ran VPN hook for {country_name} [{code}]."))
            return 0
        except Exception as exc:
            print(Color.red(f"[!] VPN hook failed: {exc}"))
            return 1

    # Honest feedback when no backend applied the location change
    print(Color.yellow(f"[!] Saved target location as {country_name} [{code}], BUT your IP was NOT changed yet."))
    print_no_backend_help()
    return 1


def cmd_rotate(args: argparse.Namespace) -> int:
    cfg = load_config()
    mode = args.mode
    before_info = None
    if args.verify:
        try:
            before_info = fetch_ip_info(proxy_url=get_active_proxy_url(cfg))
        except RuntimeError:
            pass

    rotated = False

    if mode in ("auto", "tor") and tor_control_is_listening(cfg):
        try:
            tor_control_send(cfg, ["SIGNAL NEWNYM"])
            print(Color.green("[+] Sent NEWNYM signal to Tor ControlPort (new IP circuit requested)."))
            rotated = True
        except Exception as exc:
            if mode == "tor":
                print(Color.red(f"[!] Tor rotation failed: {exc}"))
                return 1

    if not rotated and mode in ("auto", "proxy"):
        profiles = [p for p in cfg.get("profiles", []) if not is_example_profile(p) or mode == "proxy"]
        target_cc = resolve_country_input(args.country) if args.country else (cfg.get("target_country") or "").upper()
        candidates = [p for p in profiles if not target_cc or p.get("country", "").upper() == target_cc]
        if not candidates and target_cc:
            # Fall back to all non-example profiles if none match target country
            candidates = [p for p in cfg.get("profiles", []) if not is_example_profile(p)]
        if candidates:
            current = cfg.get("active_profile")
            idx = next((i for i, p in enumerate(candidates) if p["name"] == current), -1)
            next_profile = candidates[(idx + 1) % len(candidates)]
            cfg["active_profile"] = next_profile["name"]
            save_config(cfg)
            print(Color.green(f"[+] Cycled proxy profile to '{next_profile['name']}' ({next_profile.get('country', '??')})."))
            if args.apply_system_proxy:
                set_windows_proxy(True, f"{next_profile['host']}:{next_profile['port']}")
                print(Color.green(f"[+] Updated Windows system proxy -> {next_profile['host']}:{next_profile['port']}"))
            rotated = True
        elif mode == "proxy":
            print(Color.red("[!] No matching proxy profiles configured."))
            return 1

    if not rotated and mode in ("auto", "vpn"):
        try:
            if run_vpn_hook(cfg, "connect", country=args.country or cfg.get("target_country")):
                rotated = True
        except Exception as exc:
            print(Color.red(f"[!] VPN rotation hook failed: {exc}"))
            return 1

    if not rotated:
        print(Color.yellow("[!] Could not rotate IP: no active backend found."))
        print_no_backend_help()
        return 1

    if args.verify:
        time.sleep(1.5)
        try:
            after_info = fetch_ip_info(proxy_url=get_active_proxy_url(cfg))
            print_ip_diff(before_info, after_info)
        except RuntimeError as exc:
            print(Color.yellow(f"[!] Verification lookup failed: {exc}"))
    return 0


def cmd_test_profile(args: argparse.Namespace) -> int:
    cfg = load_config()
    profile = next((p for p in cfg.get("profiles", []) if p["name"].lower() == args.name.lower()), None)
    if not profile:
        print(Color.red(f"[!] Profile '{args.name}' not found."))
        return 1
    ok, ms = tcp_ping(profile["host"], int(profile["port"]), timeout=3.0)
    if not ok:
        print(Color.red(f"[FAIL] {profile['host']}:{profile['port']} is unreachable."))
        return 1
    print(Color.green(f"[OK] TCP connect to {profile['host']}:{profile['port']} succeeded ({ms:.0f} ms)."))
    try:
        info = fetch_ip_info(proxy_url=build_proxy_url(profile), timeout=10)
        print_ip_card(info, label=f"Exit IP via '{profile['name']}'")
        return 0
    except RuntimeError as exc:
        print(Color.red(f"[FAIL] Proxy IP check failed: {exc}"))
        return 1


def cmd_remove_profile(args: argparse.Namespace) -> int:
    cfg = load_config()
    before = len(cfg.get("profiles", []))
    cfg["profiles"] = [p for p in cfg.get("profiles", []) if p["name"].lower() != args.name.lower()]
    if len(cfg["profiles"]) == before:
        print(Color.red(f"[!] Profile '{args.name}' not found."))
        return 1
    if cfg.get("active_profile") and cfg["active_profile"].lower() == args.name.lower():
        cfg["active_profile"] = None
    save_config(cfg)
    print(Color.green(f"[+] Removed profile '{args.name}'."))
    return 0


def cmd_proxy_on(args: argparse.Namespace) -> int:
    cfg = load_config()
    profile = get_active_profile(cfg)
    if args.host_port:
        host_port = args.host_port
    elif profile:
        host_port = f"{profile['host']}:{profile['port']}"
    else:
        print(Color.red("[!] No active profile. Specify --host-port HOST:PORT or run set-location first."))
        return 1
    set_windows_proxy(True, host_port)
    print(Color.green(f"[+] Windows user proxy enabled -> {host_port}"))
    return 0


def cmd_proxy_off(args: argparse.Namespace) -> int:
    set_windows_proxy(False)
    print(Color.green("[+] Windows user proxy disabled."))
    return 0


def cmd_reset(args: argparse.Namespace) -> int:
    cfg = load_config()
    set_windows_proxy(False)
    cfg["active_profile"] = None
    cfg["target_country"] = None
    save_config(cfg)
    print(Color.green("[+] Reset complete: Windows proxy disabled, active profile & target country cleared."))
    return 0


def cmd_add_profile(args: argparse.Namespace) -> int:
    cfg = load_config()
    non_interactive = bool(args.name and args.host and args.port)
    name = args.name or input("Profile name (e.g., sg-1): ").strip()
    raw_country = args.country or ("" if non_interactive else input("Country code or name (e.g., SG, Singapore, DE): ").strip())
    country = resolve_country_input(raw_country) or raw_country.upper()
    city = args.city if args.city is not None else ("" if non_interactive else input("City (optional): ").strip())
    ptype = (args.type or ("http" if non_interactive else (input("Type [http/https/socks5] (default: http): ").strip() or "http"))).lower()
    host = args.host or input("Proxy host/IP: ").strip()
    port_raw = str(args.port) if args.port else input("Proxy port: ").strip()
    username = args.username if args.username is not None else ("" if non_interactive else input("Username (optional): ").strip())
    password = args.password if args.password is not None else ("" if non_interactive else input("Password (optional): ").strip())

    if not name or not host or not port_raw.isdigit() or ptype not in ("http", "https", "socks5"):
        print(Color.red("[!] Invalid profile values. Name, valid type (http/https/socks5), host, and numeric port are required."))
        return 1

    new_profile = {
        "name": name,
        "country": country,
        "city": city,
        "type": ptype,
        "host": host,
        "port": int(port_raw),
        "username": username,
        "password": password,
    }
    profiles = [p for p in cfg.get("profiles", []) if p.get("name") != name]
    profiles.append(new_profile)
    cfg["profiles"] = profiles
    save_config(cfg)
    print(Color.green(f"[+] Saved profile '{name}' ({country}) to {CONFIG_PATH}"))
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    cfg = load_config()
    interval = max(10, args.interval)
    target_cc = resolve_country_input(args.country) if args.country else (cfg.get("target_country") or "").upper() or None
    home_ip = cfg.get("home_ip")

    print(Color.bold("=== IP Watchdog Started ==="))
    print(f"  Check interval : {interval}s")
    print(f"  Target country : {target_cc or 'Any'}")
    print(f"  Saved home IP  : {home_ip or 'Not set (use `save-home`)'}")
    print(Color.dim("  Press Ctrl+C to stop.\n"))

    try:
        while True:
            stamp = time.strftime("%H:%M:%S")
            try:
                info = fetch_ip_info(proxy_url=get_active_proxy_url(cfg))
                cc = info.get("country_code", "")
                status = Color.green("OK")
                should_rotate = False

                if home_ip and info["ip"] == home_ip:
                    status = Color.red("HOME IP LEAK!")
                    should_rotate = True
                elif target_cc and cc and cc != target_cc:
                    status = Color.yellow(f"COUNTRY MISMATCH ({cc} != {target_cc})")
                    should_rotate = True

                print(f"[{stamp}] {info['ip']} ({cc or '??'}) — {status}")
                if should_rotate:
                    print(Color.yellow(f"[{stamp}] Triggering rotation..."))
                    rot_args = argparse.Namespace(
                        mode=args.mode,
                        country=target_cc,
                        apply_system_proxy=args.apply_system_proxy,
                        verify=False,
                    )
                    cmd_rotate(rot_args)
            except RuntimeError as exc:
                print(Color.red(f"[{stamp}] Lookup error: {exc}"))

            time.sleep(interval)
    except KeyboardInterrupt:
        print(Color.dim("\n[*] Watchdog stopped."))
    return 0


def interactive_pick_location(cfg: Dict[str, Any]) -> None:
    quick = ["SG", "US", "GB", "DE", "NL", "JP", "CH", "CA", "AU", "FR"]
    print(Color.bold("Pick a target location:"))
    for idx, cc in enumerate(quick, start=1):
        print(f"  [{idx:>2}] {Color.cyan(cc)}  {COMMON_COUNTRIES.get(cc, cc)}")
    profiles = [p for p in cfg.get("profiles", []) if not is_example_profile(p)]
    if profiles:
        print(Color.bold("  Saved profiles:"))
        for p in profiles:
            print(f"   • {Color.cyan(p['name'])} ({p.get('country', '??')})")
    raw = input(Color.cyan("\nEnter number, country name/code, or profile name (Enter to cancel): ")).strip()
    if not raw:
        return
    if raw.isdigit() and 1 <= int(raw) <= len(quick):
        target = quick[int(raw) - 1]
    else:
        target = raw
    cmd_set_location(argparse.Namespace(location=target, mode="auto", apply_system_proxy=False, verify=True))


def interactive_menu() -> int:
    print_banner()
    while True:
        cfg = load_config()
        backend_ok, backend_msg = has_working_backend(cfg)
        badge = Color.green(f"READY ({backend_msg})") if backend_ok else Color.yellow("NOT ROUTING — run [2] Setup Wizard")
        print(Color.bold(f"  Status: {badge} | Target: {cfg.get('target_country') or 'Any'}"))
        print()
        print(Color.bold("Choose an action:"))
        print("  [1] Check current public IP & location")
        print("  [2] Setup Wizard (Tor / Proxy / VPN)")
        print("  [3] System health check (doctor)")
        print("  [4] Pick / change target location")
        print("  [5] Rotate IP now & verify")
        print("  [6] List locations & proxy profiles")
        print("  [7] Add / test a proxy profile")
        print("  [8] Save current IP as home IP (leak check)")
        print("  [9] Start IP watchdog (auto-check & rotate)")
        print("  [R] Reset (disable Windows proxy & clear target)")
        print("  [0] Exit")
        choice = input(Color.cyan("\n> ")).strip().lower()
        print()

        if choice == "1":
            cmd_status(argparse.Namespace(proxy=None))
        elif choice == "2":
            cmd_setup(argparse.Namespace())
        elif choice == "3":
            cmd_doctor(argparse.Namespace())
        elif choice == "4":
            interactive_pick_location(cfg)
        elif choice == "5":
            cmd_rotate(argparse.Namespace(mode="auto", country=None, apply_system_proxy=False, verify=True))
        elif choice == "6":
            cmd_locations(argparse.Namespace())
        elif choice == "7":
            sub = input("  [A] Add profile  [T] Test profile  [D] Delete profile: ").strip().lower()
            if sub == "a":
                cmd_add_profile(
                    argparse.Namespace(
                        name=None, country=None, city=None, type=None, host=None, port=None, username=None, password=None
                    )
                )
            elif sub == "t":
                name = input("  Profile name to test: ").strip()
                if name:
                    cmd_test_profile(argparse.Namespace(name=name))
            elif sub == "d":
                name = input("  Profile name to remove: ").strip()
                if name:
                    cmd_remove_profile(argparse.Namespace(name=name))
        elif choice == "8":
            cmd_save_home(argparse.Namespace())
        elif choice == "9":
            raw = input("Check interval in seconds (default 60): ").strip()
            interval = int(raw) if raw.isdigit() else 60
            cmd_watch(argparse.Namespace(interval=interval, country=None, mode="auto", apply_system_proxy=False))
        elif choice == "r":
            cmd_reset(argparse.Namespace())
        elif choice == "0":
            print(Color.dim("Goodbye."))
            return 0
        else:
            print(Color.yellow("Invalid choice."))
        print()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ipchanger",
        description="User-Friendly CLI IP & Location Switcher (Tor / Proxy / VPN Hook)",
    )
    sub = parser.add_subparsers(dest="command")

    p_status = sub.add_parser("status", help="Show current public IP, location, and backend status")
    p_status.add_argument("--proxy", help="Optional HTTP/HTTPS/SOCKS5 proxy URL to test through")
    p_status.set_defaults(func=cmd_status)

    p_doc = sub.add_parser("doctor", help="Run a diagnostic check of backends, tools, and connectivity")
    p_doc.set_defaults(func=cmd_doctor)

    p_setup = sub.add_parser("setup", help="Interactive setup wizard for Tor, Proxy, or VPN hook")
    p_setup.set_defaults(func=cmd_setup)

    p_home = sub.add_parser("save-home", help="Save your current IP as home IP for leak detection")
    p_home.set_defaults(func=cmd_save_home)

    p_locs = sub.add_parser("locations", help="List common country codes and configured proxy profiles")
    p_locs.set_defaults(func=cmd_locations)

    p_set = sub.add_parser("set-location", help="Set target country (name or ISO code) or saved proxy profile")
    p_set.add_argument("location", help="Country code/name (e.g., SG, Singapore, DE) or profile name")
    p_set.add_argument("--mode", choices=["auto", "tor", "vpn"], default="auto")
    p_set.add_argument("--apply-system-proxy", action="store_true", help="Apply profile to Windows user proxy settings")
    p_set.add_argument("--verify", action="store_true", help="Verify public IP before and after switching")
    p_set.set_defaults(func=cmd_set_location)

    p_rot = sub.add_parser("rotate", help="Rotate IP via Tor, proxy pool, or VPN hook")
    p_rot.add_argument("--mode", choices=["auto", "tor", "proxy", "vpn"], default="auto")
    p_rot.add_argument("--country", help="Filter proxy pool or pass country to VPN hook")
    p_rot.add_argument("--apply-system-proxy", action="store_true")
    p_rot.add_argument("--verify", action="store_true", help="Re-check public IP after rotation")
    p_rot.set_defaults(func=cmd_rotate)

    p_test = sub.add_parser("test-profile", help="Test connectivity and exit IP for a saved proxy profile")
    p_test.add_argument("name", help="Profile name")
    p_test.set_defaults(func=cmd_test_profile)

    p_rm = sub.add_parser("remove-profile", help="Remove a saved proxy profile from config.json")
    p_rm.add_argument("name", help="Profile name")
    p_rm.set_defaults(func=cmd_remove_profile)

    p_pon = sub.add_parser("proxy-on", help="Enable Windows current-user system proxy")
    p_pon.add_argument("--host-port", help="Override host:port (defaults to active profile)")
    p_pon.set_defaults(func=cmd_proxy_on)

    p_poff = sub.add_parser("proxy-off", help="Disable Windows current-user system proxy")
    p_poff.set_defaults(func=cmd_proxy_off)

    p_reset = sub.add_parser("reset", help="Disable Windows proxy and clear active profile/target country")
    p_reset.set_defaults(func=cmd_reset)

    p_add = sub.add_parser("add-profile", help="Add or update a proxy profile in config.json")
    p_add.add_argument("--name")
    p_add.add_argument("--country")
    p_add.add_argument("--city")
    p_add.add_argument("--type", choices=["http", "https", "socks5"])
    p_add.add_argument("--host")
    p_add.add_argument("--port", type=int)
    p_add.add_argument("--username")
    p_add.add_argument("--password")
    p_add.set_defaults(func=cmd_add_profile)

    p_watch = sub.add_parser("watch", help="Monitor IP and auto-rotate on home IP leak or country mismatch")
    p_watch.add_argument("--interval", type=int, default=60, help="Seconds between checks (min 10)")
    p_watch.add_argument("--country", help="Required 2-letter country code or name")
    p_watch.add_argument("--mode", choices=["auto", "tor", "proxy", "vpn"], default="auto")
    p_watch.add_argument("--apply-system-proxy", action="store_true")
    p_watch.set_defaults(func=cmd_watch)

    return parser


def main() -> int:
    enable_windows_ansi()
    parser = build_parser()
    args = parser.parse_args()
    if not args.command:
        return interactive_menu()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
