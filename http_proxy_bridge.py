#!/usr/bin/env python3
"""
Zero-dependency Local HTTP/HTTPS -> SOCKS5 Bridge.

Windows WinINET and Chromium browsers handle standard HTTP proxy settings
(`127.0.0.1:8118`) far more reliably than `socks=127.0.0.1:9050`.
This bridge accepts HTTP and HTTPS (CONNECT) requests on localhost and
forwards them through Tor's SOCKS5 port with remote DNS resolution (socks5h).
"""

from __future__ import annotations

import select
import socket
import threading
import urllib.parse
from typing import Optional

import ipchanger


class HttpToSocks5Bridge:
    def __init__(
        self,
        listen_host: str = "127.0.0.1",
        listen_port: int = 8118,
        socks_host: str = "127.0.0.1",
        socks_port: int = 9050,
    ) -> None:
        self.listen_host = listen_host
        self.listen_port = listen_port
        self.socks_host = socks_host
        self.socks_port = socks_port
        self._server: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

    def is_running(self) -> bool:
        return self._server is not None and not self._stop_event.is_set()

    def start(self) -> int:
        if self.is_running():
            return self.listen_port
        self._stop_event.clear()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((self.listen_host, self.listen_port))
        srv.listen(128)
        srv.settimeout(0.5)
        self._server = srv
        self.listen_port = srv.getsockname()[1]

        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()
        return self.listen_port

    def stop(self) -> None:
        self._stop_event.set()
        if self._server is not None:
            try:
                self._server.close()
            except OSError:
                pass
            self._server = None

    def _accept_loop(self) -> None:
        assert self._server is not None
        while not self._stop_event.is_set():
            try:
                client, _ = self._server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(client,), daemon=True).start()

    def _relay(self, a: socket.socket, b: socket.socket) -> None:
        sockets = [a, b]
        try:
            while not self._stop_event.is_set():
                readable, _, exceptional = select.select(sockets, [], sockets, 1.0)
                if exceptional:
                    break
                for sock in readable:
                    data = sock.recv(16384)
                    if not data:
                        return
                    target = b if sock is a else a
                    target.sendall(data)
        except OSError:
            pass

    def _handle_client(self, client: socket.socket) -> None:
        upstream: Optional[socket.socket] = None
        try:
            client.settimeout(15)
            data = b""
            while b"\r\n\r\n" not in data and len(data) < 65536:
                chunk = client.recv(4096)
                if not chunk:
                    return
                data += chunk

            header_end = data.find(b"\r\n\r\n")
            if header_end == -1:
                return
            header_bytes = data[:header_end]
            remainder = data[header_end + 4 :]

            lines = header_bytes.split(b"\r\n")
            if not lines:
                return
            first_line = lines[0].decode("latin-1", errors="replace").split()
            if len(first_line) < 2:
                return
            method, target = first_line[0].upper(), first_line[1]

            if method == "CONNECT":
                if ":" in target:
                    host, port_str = target.rsplit(":", 1)
                    port = int(port_str)
                else:
                    host, port = target, 443
                host = host.strip("[]")
                upstream = ipchanger._socks5_connect(
                    self.socks_host, self.socks_port, host, port, timeout=20
                )
                client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                if remainder:
                    upstream.sendall(remainder)
                self._relay(client, upstream)
            else:
                parsed = urllib.parse.urlparse(target)
                host = parsed.hostname
                port = parsed.port or 80
                if not host:
                    for hline in lines[1:]:
                        if hline.lower().startswith(b"host:"):
                            hval = hline.split(b":", 1)[1].strip().decode("latin-1")
                            if ":" in hval:
                                host, p = hval.rsplit(":", 1)
                                port = int(p)
                            else:
                                host = hval
                            break
                if not host:
                    client.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
                    return
                path = parsed.path or "/"
                if parsed.query:
                    path = f"{path}?{parsed.query}"
                version = first_line[2] if len(first_line) >= 3 else "HTTP/1.1"
                rebuilt = [f"{method} {path} {version}".encode("latin-1")]
                for hline in lines[1:]:
                    if hline.lower().startswith(b"proxy-connection:"):
                        continue
                    rebuilt.append(hline)
                rebuilt.append(b"Connection: close")
                req_bytes = b"\r\n".join(rebuilt) + b"\r\n\r\n" + remainder

                upstream = ipchanger._socks5_connect(
                    self.socks_host, self.socks_port, host, port, timeout=20
                )
                upstream.sendall(req_bytes)
                self._relay(client, upstream)
        except Exception:
            try:
                client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            except OSError:
                pass
        finally:
            for s in (upstream, client):
                if s is not None:
                    try:
                        s.close()
                    except OSError:
                        pass
