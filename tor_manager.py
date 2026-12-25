#!/usr/bin/env python3
"""
Tor Runtime Manager — Automatic Tor Expert Bundle downloader & process manager.

Downloads the official Windows Tor Expert Bundle from torproject.org into
`./tor_runtime/`, verifies extraction safely, generates `torrc`, and manages
the `tor.exe` lifecycle with live bootstrap progress callbacks.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tarfile
import threading
import urllib.request
from pathlib import Path
from typing import Callable, Optional

BASE_DIR = Path(__file__).resolve().parent
TOR_RUNTIME_DIR = BASE_DIR / "tor_runtime"
TOR_DOWNLOAD_PAGE = "https://www.torproject.org/download/tor/"
FALLBACK_TOR_URL = "https://dist.torproject.org/torbrowser/16.0.4/tor-expert-bundle-windows-x86_64-16.0.4.tar.gz"

LogFn = Callable[[str], None]
ProgressFn = Callable[[float, str], None]  # (0..100, status label)


def find_tor_exe() -> Optional[Path]:
    """Return path to tor.exe inside ./tor_runtime or on system PATH."""
    candidates = [
        TOR_RUNTIME_DIR / "tor" / "tor.exe",
        TOR_RUNTIME_DIR / "tor.exe",
    ]
    for path in candidates:
        if path.is_file():
            return path

    # Search recursively just in case archive layout shifts
    if TOR_RUNTIME_DIR.exists():
        for match in TOR_RUNTIME_DIR.rglob("tor.exe"):
            if match.is_file():
                return match

    system_tor = shutil.which("tor")
    if system_tor:
        return Path(system_tor)
    return None


def get_latest_tor_bundle_url(timeout: int = 15) -> str:
    """Fetch the latest stable Windows x86_64 Tor Expert Bundle URL."""
    try:
        req = urllib.request.Request(
            TOR_DOWNLOAD_PAGE,
            headers={"User-Agent": "IPChangerDesktop/2.0"},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        pattern = r"https://dist\.torproject\.org/torbrowser/[^\s\"'<>]+tor-expert-bundle-windows-x86_64-[^\s\"'<>]+\.tar\.gz"
        urls = list(dict.fromkeys(re.findall(pattern, html)))
        # Prefer stable releases over alpha (e.g. 17.0a2)
        stable = [u for u in urls if not re.search(r"-\d+\.\d+a\d+\.tar\.gz$", u)]
        if stable:
            return stable[0]
        if urls:
            return urls[0]
    except Exception:
        pass
    return FALLBACK_TOR_URL


def _safe_extract_tar(archive_path: Path, dest_dir: Path) -> None:
    dest_resolved = dest_dir.resolve()
    with tarfile.open(archive_path, "r:gz") as tar:
        members = tar.getmembers()
        for member in members:
            target = (dest_dir / member.name).resolve()
            if not str(target).startswith(str(dest_resolved)):
                raise RuntimeError(f"Unsafe path in archive: {member.name}")
        tar.extractall(path=dest_dir, members=members)


def download_and_install_tor(
    progress_cb: Optional[ProgressFn] = None,
    log_cb: Optional[LogFn] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Path:
    """Download and extract the official Windows Tor Expert Bundle."""
    def log(msg: str) -> None:
        if log_cb:
            log_cb(msg)

    def prog(pct: float, label: str) -> None:
        if progress_cb:
            progress_cb(max(0.0, min(100.0, pct)), label)

    TOR_RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    archive_path = TOR_RUNTIME_DIR / "tor-expert-bundle.tar.gz"

    prog(2, "Finding latest Tor Expert Bundle...")
    url = get_latest_tor_bundle_url()
    filename = url.rsplit("/", 1)[-1]
    log(f"Downloading {filename} from torproject.org...")

    req = urllib.request.Request(url, headers={"User-Agent": "IPChangerDesktop/2.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        total = int(resp.headers.get("Content-Length") or 0)
        downloaded = 0
        chunk_size = 64 * 1024
        with open(archive_path, "wb") as out:
            while True:
                if cancel_event and cancel_event.is_set():
                    raise RuntimeError("Download cancelled by user.")
                chunk = resp.read(chunk_size)
                if not chunk:
                    break
                out.write(chunk)
                downloaded += len(chunk)
                if total > 0:
                    pct = 5.0 + (downloaded / total) * 80.0
                    mb_done = downloaded / (1024 * 1024)
                    mb_total = total / (1024 * 1024)
                    prog(pct, f"Downloading Tor... {mb_done:.1f} / {mb_total:.1f} MB")
                else:
                    mb_done = downloaded / (1024 * 1024)
                    prog(40.0, f"Downloading Tor... {mb_done:.1f} MB")

    prog(88, "Extracting Tor Expert Bundle...")
    log("Extracting archive into tor_runtime/ ...")
    try:
        _safe_extract_tar(archive_path, TOR_RUNTIME_DIR)
    finally:
        if archive_path.exists():
            try:
                archive_path.unlink()
            except OSError:
                pass

    tor_exe = find_tor_exe()
    if not tor_exe:
        raise RuntimeError("Tor archive extracted, but tor.exe was not found.")

    prog(100, "Tor ready!")
    log(f"Tor installed successfully: {tor_exe}")
    return tor_exe


def write_runtime_torrc(
    country_code: Optional[str] = None,
    socks_port: int = 9050,
    control_port: int = 9051,
) -> Path:
    """Create tor_runtime/torrc with sane defaults and optional ExitNodes country."""
    TOR_RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    data_dir = TOR_RUNTIME_DIR / "data_runtime"
    data_dir.mkdir(parents=True, exist_ok=True)

    lines = [
        "# Auto-generated by IP Changer Desktop App",
        f"SocksPort 127.0.0.1:{socks_port}",
        f"ControlPort 127.0.0.1:{control_port}",
        "CookieAuthentication 0",
        f"DataDirectory {data_dir}",
    ]

    geoip = TOR_RUNTIME_DIR / "data" / "geoip"
    geoip6 = TOR_RUNTIME_DIR / "data" / "geoip6"
    if geoip.is_file():
        lines.append(f"GeoIPFile {geoip}")
    if geoip6.is_file():
        lines.append(f"GeoIPv6File {geoip6}")

    if country_code and len(country_code) == 2 and country_code.isalpha():
        lines.append(f"ExitNodes {{{country_code.lower()}}}")
        lines.append("StrictNodes 1")

    torrc_path = TOR_RUNTIME_DIR / "torrc"
    torrc_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return torrc_path


class TorProcess:
    """Manages a local tor.exe subprocess and reports bootstrap progress."""

    def __init__(self) -> None:
        self.proc: Optional[subprocess.Popen[str]] = None
        self._reader_thread: Optional[threading.Thread] = None
        self.bootstrapped: int = 0
        self.last_error: str = ""

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(
        self,
        tor_exe: Path,
        torrc_path: Path,
        progress_cb: Optional[ProgressFn] = None,
        log_cb: Optional[LogFn] = None,
        ready_event: Optional[threading.Event] = None,
    ) -> None:
        self.stop()
        self.bootstrapped = 0
        self.last_error = ""

        creationflags = 0
        if os.name == "nt":
            creationflags = subprocess.CREATE_NO_WINDOW

        cmd = [str(tor_exe), "-f", str(torrc_path)]
        if log_cb:
            log_cb(f"Starting Tor: {' '.join(cmd)}")

        self.proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
            cwd=str(tor_exe.parent),
        )

        def read_output() -> None:
            assert self.proc is not None and self.proc.stdout is not None
            for raw_line in self.proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                if "[err]" in line.lower() or "problem bootstrapping" in line.lower():
                    self.last_error = line
                m = re.search(r"Bootstrapped\s+(\d+)%\s*\(([^)]*)\):?\s*(.*)", line)
                if m:
                    pct = int(m.group(1))
                    summary = m.group(3) or m.group(2)
                    self.bootstrapped = pct
                    if progress_cb:
                        progress_cb(pct, f"Connecting Tor... {pct}% ({summary})")
                    if log_cb:
                        log_cb(f"Tor: Bootstrapped {pct}% — {summary}")
                    if pct >= 100 and ready_event:
                        ready_event.set()
                elif log_cb and ("[warn]" in line.lower() or "[err]" in line.lower()):
                    log_cb(f"Tor: {line}")

            if ready_event and not ready_event.is_set() and self.bootstrapped < 100:
                if not self.last_error:
                    self.last_error = "Tor exited before finishing bootstrap."

        self._reader_thread = threading.Thread(target=read_output, daemon=True)
        self._reader_thread.start()

    def stop(self) -> None:
        if self.proc is not None:
            if self.proc.poll() is None:
                try:
                    self.proc.terminate()
                    self.proc.wait(timeout=4)
                except Exception:
                    try:
                        self.proc.kill()
                    except Exception:
                        pass
            self.proc = None
        self.bootstrapped = 0
