#!/usr/bin/env python3
"""
IP Changer v3.0 — Modern Dark Skeuomorphic Desktop App

High-end dark-mode desktop UI with tactile skeuomorphic hardware controls:
  - Brushed obsidian chassis with specular bevels & recessed OLED displays
  - Centerpiece circular metallic power dial with live LED status ring
  - Built-in crisp wireframe globe emblem (no checkerboard artifacts)
  - Automatic Tor Expert Bundle download & 0%->100% bootstrap progress
  - Local HTTP->SOCKS5 bridge (127.0.0.1:8118) + Windows System Proxy
  - One-click Restart Chrome (restores your normal tabs on the new IP!)
  - Optional Chrome extension folder shortcut & Auto-Rotate timer
"""

from __future__ import annotations

import os
import queue
import shutil
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Callable, Dict, List, Optional, Tuple

import http_proxy_bridge
import ipchanger
import tor_manager

# Modern Dark Skeuomorphism Palette (Obsidian / Brushed Slate / Emerald LED)
BG_CHASSIS = "#0b0e14"
BG_DECK = "#121620"
SURFACE = "#171c28"
SURFACE_HI = "#1f2636"
SURFACE_PRESSED = "#10141c"
RECESS_BG = "#070a0f"

BEVEL_LIGHT = "#2e364a"
BEVEL_SUBTLE = "#232a3a"
BEVEL_DARK = "#05070b"

TEXT_PRIMARY = "#f1f5f9"
TEXT_SECONDARY = "#94a3b8"
TEXT_MUTED = "#64748b"

LED_CYAN = "#38bdf8"
LED_CYAN_DIM = "#0c4a6e"
LED_GREEN = "#22c55e"
LED_GREEN_BRIGHT = "#4ade80"
LED_GREEN_DIM = "#064e3b"
LED_AMBER = "#f59e0b"
LED_AMBER_DIM = "#451a03"
LED_RED = "#ef4444"
LED_RED_DIM = "#450a0a"
LED_OFF = "#334155"

COUNTRY_CHOICES: List[Tuple[str, str]] = [
    ("Any (Auto)", ""),
    ("Singapore [SG]", "SG"),
    ("United States [US]", "US"),
    ("Japan [JP]", "JP"),
    ("Germany [DE]", "DE"),
    ("Netherlands [NL]", "NL"),
    ("United Kingdom [GB]", "GB"),
    ("Switzerland [CH]", "CH"),
    ("Canada [CA]", "CA"),
    ("Australia [AU]", "AU"),
    ("France [FR]", "FR"),
    ("Sweden [SE]", "SE"),
    ("Finland [FI]", "FI"),
    ("Norway [NO]", "NO"),
    ("Iceland [IS]", "IS"),
    ("South Korea [KR]", "KR"),
    ("Hong Kong [HK]", "HK"),
    ("Romania [RO]", "RO"),
]


def _round_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, r: float = 12, **kwargs) -> int:
    pts = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, **kwargs)


class SkeuoButton(tk.Canvas):
    """Tactile raised skeuomorphic button with specular rim, depth lip & hover/press."""

    def __init__(
        self,
        parent: tk.Widget,
        text: str,
        command: Callable[[], None],
        width: int = 120,
        height: int = 38,
        radius: int = 10,
        base_color: str = SURFACE_HI,
        hover_color: str = "#273045",
        rim_color: str = "#38435c",
        fg: str = TEXT_PRIMARY,
        accent_dot: Optional[str] = None,
        font: Tuple[str, int, str] = ("Segoe UI", 9, "bold"),
        parent_bg: str = SURFACE,
    ) -> None:
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._text = text
        self._command = command
        self._btn_w = width
        self._btn_h = height
        self._r = radius
        self._base = base_color
        self._hover = hover_color
        self._rim = rim_color
        self._fg = fg
        self._accent_dot = accent_dot
        self._font = font
        self._state = "normal"  # normal | hover | pressed

        self.bind("<Enter>", lambda _e: self._set_state("hover"))
        self.bind("<Leave>", lambda _e: self._set_state("normal"))
        self.bind("<ButtonPress-1>", lambda _e: self._set_state("pressed"))
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Configure>", self._on_configure)
        self._draw()

    def _on_configure(self, event: tk.Event) -> None:
        if event.width > 10 and event.height > 10:
            self._btn_w = event.width
            self._btn_h = event.height
            self._draw()

    def _set_state(self, state: str) -> None:
        self._state = state
        self._draw()

    def _on_release(self, event: tk.Event) -> None:
        inside = 0 <= event.x <= self._btn_w and 0 <= event.y <= self._btn_h
        self._set_state("hover" if inside else "normal")
        if inside and self._command:
            self._command()

    def set_text(self, text: str) -> None:
        self._text = text
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w, h, r = self._btn_w, self._btn_h, self._r
        pressed = self._state == "pressed"
        fill = SURFACE_PRESSED if pressed else (self._hover if self._state == "hover" else self._base)
        y_off = 2 if pressed else 0

        # Bottom cast shadow
        if not pressed:
            _round_rect(self, 2, 4, w - 2, h - 1, r=r, fill=BEVEL_DARK, outline="")
        # Outer bevel lip
        _round_rect(self, 1, 1 + y_off, w - 1, h - 3 + y_off, r=r, fill=self._rim, outline="")
        # Main tactile face
        _round_rect(self, 2, 2 + y_off, w - 2, h - 5 + y_off, r=max(4, r - 1), fill=fill, outline="")
        # Subtle top specular highlight
        if not pressed:
            self.create_line(r, 3, w - r, 3, fill="#475569", width=1)

        cx = w / 2
        cy = (h - 3) / 2 + y_off
        if self._accent_dot:
            self.create_oval(12, cy - 3, 18, cy + 3, fill=self._accent_dot, outline="")
            self.create_text(cx + 5, cy, text=self._text, fill=self._fg, font=self._font)
        else:
            self.create_text(cx, cy, text=self._text, fill=self._fg, font=self._font)


class PowerDial(tk.Canvas):
    """Centerpiece circular skeuomorphic power dial with glowing LED ring."""

    def __init__(self, parent: tk.Widget, command: Callable[[], None], size: int = 164, bg: str = BG_DECK) -> None:
        super().__init__(parent, width=size, height=size, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self._size = size
        self._command = command
        self._mode = "offline"  # offline | connecting | downloading | connected
        self._hover = False
        self._pressed = False

        self.bind("<Enter>", lambda _e: self._update(hover=True))
        self.bind("<Leave>", lambda _e: self._update(hover=False, pressed=False))
        self.bind("<ButtonPress-1>", lambda _e: self._update(pressed=True))
        self.bind("<ButtonRelease-1>", self._on_release)
        self._draw()

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        self._draw()

    def _update(self, hover: Optional[bool] = None, pressed: Optional[bool] = None) -> None:
        if hover is not None:
            self._hover = hover
        if pressed is not None:
            self._pressed = pressed
        self._draw()

    def _on_release(self, _event: tk.Event) -> None:
        self._pressed = False
        self._draw()
        if self._command:
            self._command()

    def _draw(self) -> None:
        self.delete("all")
        s = self._size
        c = s / 2

        if self._mode == "connected":
            led, glow, label, sub = LED_GREEN_BRIGHT, "#0a3b22", "CONNECTED", "CLICK TO STOP"
        elif self._mode == "downloading":
            led, glow, label, sub = LED_CYAN, "#0a2d44", "INSTALLING", "AUTO-TOR"
        elif self._mode == "connecting":
            led, glow, label, sub = LED_AMBER, "#3d2506", "CONNECTING", "PLEASE WAIT"
        else:
            led, glow, label, sub = "#475569", "#131926", "CONNECT", "AUTO-TOR"

        # Soft outer ambient halo
        self.create_oval(6, 6, s - 6, s - 6, fill=glow, outline="")
        # Deep recessed housing socket
        self.create_oval(14, 14, s - 14, s - 14, fill=BEVEL_DARK, outline="#1f2937", width=1)
        # LED status ring
        self.create_oval(19, 19, s - 19, s - 19, fill="", outline=led, width=3)

        # Raised metallic dial cap
        off = 2 if self._pressed else 0
        cap_bg = "#131823" if self._pressed else ("#222a3c" if self._hover else "#1a2030")
        cap_rim = "#475569" if self._hover else "#334155"
        self.create_oval(27, 27 + off, s - 27, s - 27 + off, fill=BEVEL_DARK, outline="")
        self.create_oval(26, 25 + off, s - 26, s - 29 + off, fill=cap_bg, outline=cap_rim, width=2)
        # Inner brushed ring
        self.create_oval(33, 32 + off, s - 33, s - 36 + off, fill="", outline="#273145", width=1)

        # Crisp vector power symbol (arc + stem)
        py = c - 14 + off
        self.create_arc(c - 15, py - 15, c + 15, py + 15, start=130, extent=280, style="arc", outline=led, width=3)
        self.create_line(c, py - 19, c, py - 3, fill=led, width=3, capstyle="round")

        self.create_text(c, c + 16 + off, text=label, fill=TEXT_PRIMARY, font=("Segoe UI", 10, "bold"))
        self.create_text(c, c + 31 + off, text=sub, fill=TEXT_MUTED, font=("Segoe UI", 7, "bold"))


def draw_globe_emblem(canvas: tk.Canvas, size: int = 40, accent: str = LED_CYAN) -> None:
    """Crisp wireframe globe emblem matching the user's uploaded globe style (transparent bg)."""
    canvas.delete("all")
    pad = 4
    x1, y1, x2, y2 = pad, pad, size - pad, size - pad
    cx = cy = size / 2
    r = (size - pad * 2) / 2

    # Subtle radial backing halo
    canvas.create_oval(2, 2, size - 2, size - 2, fill="#0e1a2b", outline="#28354c", width=1)
    # Outer globe sphere
    canvas.create_oval(x1, y1, x2, y2, outline=TEXT_PRIMARY, width=2)
    # Vertical meridian arcs
    canvas.create_oval(cx - r * 0.48, y1, cx + r * 0.48, y2, outline=TEXT_PRIMARY, width=1.6)
    canvas.create_line(cx, y1, cx, y2, fill=TEXT_PRIMARY, width=1.6)
    # Horizontal latitude lines
    canvas.create_line(x1, cy, x2, cy, fill=TEXT_PRIMARY, width=1.6)
    canvas.create_arc(x1 + 2, y1 - r * 0.42, x2 - 2, y1 + r * 0.56, start=205, extent=130, style="arc", outline=TEXT_PRIMARY, width=1.5)
    canvas.create_arc(x1 + 2, y2 - r * 0.56, x2 - 2, y2 + r * 0.42, start=25, extent=130, style="arc", outline=TEXT_PRIMARY, width=1.5)
    # Tiny glowing status node
    canvas.create_oval(x2 - 8, y2 - 8, x2 - 1, y2 - 1, fill=accent, outline=BG_CHASSIS, width=1.5)


class IPChangerApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("IP Changer — Dark Skeuo Edition")
        self.root.geometry("760x710")
        self.root.minsize(720, 660)
        self.root.configure(bg=BG_CHASSIS)

        self.cfg = ipchanger.load_config()
        self.tor = tor_manager.TorProcess()
        self.http_bridge = http_proxy_bridge.HttpToSocks5Bridge(
            listen_host="127.0.0.1",
            listen_port=8118,
            socks_host=self.cfg.get("tor", {}).get("socks_host", "127.0.0.1"),
            socks_port=int(self.cfg.get("tor", {}).get("socks_port", 9050)),
        )
        self.ui_queue: "queue.Queue[Tuple[str, object]]" = queue.Queue()
        self.cancel_event = threading.Event()
        self.busy = False
        self.connected = False
        self.proxy_applied_by_app = False
        self.last_ip_info: Optional[Dict[str, str]] = None
        self.auto_rotate_job: Optional[str] = None

        self._setup_styles()
        self._build_ui()
        self._refresh_tor_badge()
        self._load_saved_target()
        self._start_queue_poll()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.log("IP Changer v3.0 initialized. Checking public IP...")
        self.check_ip_async(use_tor_if_connected=True)

    def _setup_styles(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Skeuo.Horizontal.TProgressbar",
            troughcolor=RECESS_BG,
            background=LED_GREEN,
            bordercolor=BEVEL_SUBTLE,
            lightcolor=LED_GREEN_BRIGHT,
            darkcolor=LED_GREEN_DIM,
            thickness=10,
        )
        style.configure(
            "Skeuo.TCombobox",
            fieldbackground=RECESS_BG,
            background=SURFACE_HI,
            foreground=TEXT_PRIMARY,
            arrowcolor=LED_CYAN,
            bordercolor=BEVEL_LIGHT,
            lightcolor=BEVEL_SUBTLE,
            darkcolor=BEVEL_DARK,
            padding=6,
        )
        style.map(
            "Skeuo.TCombobox",
            fieldbackground=[("readonly", RECESS_BG)],
            foreground=[("readonly", TEXT_PRIMARY)],
            selectbackground=[("readonly", "#1e293b")],
            selectforeground=[("readonly", TEXT_PRIMARY)],
        )

    def _make_card(self, parent: tk.Widget, pady: Tuple[int, int] = (0, 12)) -> tk.Frame:
        # Outer dark shadow + top specular bevel frame
        bevel = tk.Frame(parent, bg=BEVEL_LIGHT, padx=1, pady=1)
        bevel.pack(fill="x", pady=pady)
        inner = tk.Frame(bevel, bg=SURFACE, padx=16, pady=14)
        inner.pack(fill="both", expand=True)
        return inner

    def _build_ui(self) -> None:
        chassis = tk.Frame(self.root, bg=BG_CHASSIS, padx=16, pady=14)
        chassis.pack(fill="both", expand=True)

        # Brushed inner deck with subtle rim
        deck_rim = tk.Frame(chassis, bg=BEVEL_SUBTLE, padx=1, pady=1)
        deck_rim.pack(fill="both", expand=True)
        deck = tk.Frame(deck_rim, bg=BG_DECK, padx=18, pady=16)
        deck.pack(fill="both", expand=True)

        # === HEADER ===
        header = tk.Frame(deck, bg=BG_DECK)
        header.pack(fill="x", pady=(0, 14))

        left_brand = tk.Frame(header, bg=BG_DECK)
        left_brand.pack(side="left")

        self.globe_canvas = tk.Canvas(left_brand, width=44, height=44, bg=BG_DECK, highlightthickness=0, bd=0)
        self.globe_canvas.pack(side="left", padx=(0, 12))
        draw_globe_emblem(self.globe_canvas, size=44, accent=LED_OFF)

        wordmark = tk.Frame(left_brand, bg=BG_DECK)
        wordmark.pack(side="left")
        title_line = tk.Frame(wordmark, bg=BG_DECK)
        title_line.pack(anchor="w")
        tk.Label(title_line, text="IP CHANGER", font=("Segoe UI", 16, "bold"), bg=BG_DECK, fg=TEXT_PRIMARY).pack(side="left")
        tk.Label(
            title_line,
            text="  v3.0  ",
            font=("Consolas", 8, "bold"),
            bg="#1a2234",
            fg=LED_CYAN,
            padx=2,
            pady=1,
        ).pack(side="left", padx=(8, 0))
        tk.Label(
            wordmark,
            text="Private Tor Routing • Regular Chrome Ready",
            font=("Segoe UI", 8),
            bg=BG_DECK,
            fg=TEXT_SECONDARY,
        ).pack(anchor="w")

        # Status LED pill
        pill_rim = tk.Frame(header, bg=BEVEL_LIGHT, padx=1, pady=1)
        pill_rim.pack(side="right", pady=6)
        self.status_pill = tk.Label(
            pill_rim,
            text="  ●  OFFLINE  ",
            font=("Consolas", 9, "bold"),
            bg=RECESS_BG,
            fg=TEXT_SECONDARY,
            padx=12,
            pady=6,
        )
        self.status_pill.pack()

        # === MAIN HERO ROW: POWER DIAL + OLED IP SCREEN ===
        hero = tk.Frame(deck, bg=BG_DECK)
        hero.pack(fill="x", pady=(0, 14))

        # Left: Circular Skeuomorphic Power Dial
        dial_wrap = tk.Frame(hero, bg=BG_DECK)
        dial_wrap.pack(side="left", padx=(4, 18))
        self.power_dial = PowerDial(dial_wrap, command=self._on_connect_toggle, size=164, bg=BG_DECK)
        self.power_dial.pack()

        # Right: Recessed OLED Telemetry Screen
        oled_bevel = tk.Frame(hero, bg=BEVEL_LIGHT, padx=1, pady=1)
        oled_bevel.pack(side="left", fill="both", expand=True)
        oled_inner = tk.Frame(oled_bevel, bg=RECESS_BG, padx=18, pady=14)
        oled_inner.pack(fill="both", expand=True)

        oled_top = tk.Frame(oled_inner, bg=RECESS_BG)
        oled_top.pack(fill="x")
        tk.Label(
            oled_top,
            text="PUBLIC IP TELEMETRY",
            font=("Consolas", 8, "bold"),
            bg=RECESS_BG,
            fg=TEXT_MUTED,
        ).pack(side="left")
        self.leak_badge = tk.Label(
            oled_top,
            text="CHECKING",
            font=("Consolas", 8, "bold"),
            bg="#151b26",
            fg=TEXT_SECONDARY,
            padx=8,
            pady=2,
        )
        self.leak_badge.pack(side="right")

        self.ip_label = tk.Label(
            oled_inner,
            text="—",
            font=("Consolas", 20, "bold"),
            bg=RECESS_BG,
            fg=LED_CYAN,
            anchor="w",
        )
        self.ip_label.pack(fill="x", pady=(10, 6))

        # Thin horizontal divider inside OLED
        tk.Frame(oled_inner, bg="#192130", height=1).pack(fill="x", pady=(0, 8))

        self.loc_label = tk.Label(
            oled_inner,
            text="Location  :  —",
            font=("Segoe UI", 10, "bold"),
            bg=RECESS_BG,
            fg=TEXT_PRIMARY,
            anchor="w",
        )
        self.loc_label.pack(fill="x")
        self.isp_label = tk.Label(
            oled_inner,
            text="ISP / TZ   :  —",
            font=("Consolas", 8),
            bg=RECESS_BG,
            fg=TEXT_SECONDARY,
            anchor="w",
        )
        self.isp_label.pack(fill="x", pady=(4, 6))

        # Compact Tor runtime status inside OLED footer
        oled_foot = tk.Frame(oled_inner, bg=RECESS_BG)
        oled_foot.pack(fill="x", pady=(4, 0))
        self.tor_badge = tk.Label(
            oled_foot,
            text="TOR: CHECKING",
            font=("Consolas", 7, "bold"),
            bg="#111722",
            fg=TEXT_MUTED,
            padx=7,
            pady=2,
        )
        self.tor_badge.pack(side="left")
        self.bridge_badge = tk.Label(
            oled_foot,
            text="BRIDGE: 127.0.0.1:8118",
            font=("Consolas", 7, "bold"),
            bg="#111722",
            fg=TEXT_MUTED,
            padx=7,
            pady=2,
        )
        self.bridge_badge.pack(side="right")

        # === CONTROLS CARD ===
        ctrl = self._make_card(deck, pady=(0, 12))

        top_ctrl = tk.Frame(ctrl, bg=SURFACE)
        top_ctrl.pack(fill="x", pady=(0, 12))

        tk.Label(top_ctrl, text="EXIT NODE", font=("Consolas", 8, "bold"), bg=SURFACE, fg=TEXT_MUTED).pack(side="left")

        self.country_var = tk.StringVar(value=COUNTRY_CHOICES[0][0])
        self.country_combo = ttk.Combobox(
            top_ctrl,
            textvariable=self.country_var,
            values=[label for label, _ in COUNTRY_CHOICES],
            state="readonly",
            style="Skeuo.TCombobox",
            width=22,
            font=("Segoe UI", 9, "bold"),
        )
        self.country_combo.pack(side="left", padx=(10, 16))
        self.country_combo.bind("<<ComboboxSelected>>", self._on_country_selected)

        # Primary action buttons inside controls card
        self.rotate_btn = SkeuoButton(
            top_ctrl,
            text="↻  ROTATE IP",
            command=self._on_rotate,
            width=140,
            height=38,
            base_color="#0e4a6f",
            hover_color="#125d8a",
            rim_color="#38bdf8",
            fg="#f0f9ff",
            parent_bg=SURFACE,
        )
        self.rotate_btn.pack(side="right", padx=(8, 0))

        self.restart_chrome_btn = SkeuoButton(
            top_ctrl,
            text="⟳  RESTART CHROME",
            command=self._on_restart_chrome,
            width=170,
            height=38,
            base_color="#1f293d",
            hover_color="#2a3854",
            rim_color="#475569",
            fg=TEXT_PRIMARY,
            accent_dot=LED_AMBER,
            parent_bg=SURFACE,
        )
        self.restart_chrome_btn.pack(side="right")

        # Options row
        opts_row = tk.Frame(ctrl, bg=SURFACE)
        opts_row.pack(fill="x", pady=(0, 10))

        self.sys_proxy_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            opts_row,
            text="Windows System Proxy (HTTP bridge 127.0.0.1:8118)",
            variable=self.sys_proxy_var,
            bg=SURFACE,
            fg=TEXT_PRIMARY,
            selectcolor=RECESS_BG,
            activebackground=SURFACE,
            activeforeground=TEXT_PRIMARY,
            font=("Segoe UI", 9),
        ).pack(side="left")

        auto_wrap = tk.Frame(opts_row, bg=SURFACE)
        auto_wrap.pack(side="right")
        self.auto_rot_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            auto_wrap,
            text="Auto-Rotate every",
            variable=self.auto_rot_var,
            bg=SURFACE,
            fg=TEXT_SECONDARY,
            selectcolor=RECESS_BG,
            activebackground=SURFACE,
            activeforeground=TEXT_PRIMARY,
            font=("Segoe UI", 9),
            command=self._toggle_auto_rotate,
        ).pack(side="left")
        self.auto_min_var = tk.StringVar(value="5")
        tk.Spinbox(
            auto_wrap,
            from_=1,
            to=60,
            width=3,
            textvariable=self.auto_min_var,
            bg=RECESS_BG,
            fg=LED_CYAN,
            buttonbackground=SURFACE_HI,
            relief="flat",
            highlightbackground=BEVEL_LIGHT,
            highlightthickness=1,
            font=("Consolas", 9, "bold"),
        ).pack(side="left", padx=5)
        tk.Label(auto_wrap, text="min", bg=SURFACE, fg=TEXT_SECONDARY, font=("Segoe UI", 9)).pack(side="left")

        # Recessed progress track
        self.progress_label = tk.Label(
            ctrl,
            text="Idle — Click the power dial to connect",
            font=("Consolas", 8),
            bg=SURFACE,
            fg=TEXT_SECONDARY,
            anchor="w",
        )
        self.progress_label.pack(fill="x", pady=(2, 4))
        self.progress_bar = ttk.Progressbar(
            ctrl, mode="determinate", maximum=100, style="Skeuo.Horizontal.TProgressbar"
        )
        self.progress_bar.pack(fill="x")

        # === TACTILE UTILITY DOCK ===
        dock = tk.Frame(deck, bg=BG_DECK)
        dock.pack(fill="x", pady=(0, 12))

        utils = [
            ("CHECK IP", lambda: self.check_ip_async(use_tor_if_connected=True)),
            ("SAVE HOME IP", self._on_save_home),
            ("CHROME EXT", self._on_open_extension_folder),
            ("PROTECTED BROWSER", self._on_open_protected_browser),
            ("RESET PROXY", self._on_reset_proxy),
        ]
        for idx, (label, cmd) in enumerate(utils):
            btn = SkeuoButton(
                dock,
                text=label,
                command=cmd,
                width=124,
                height=34,
                radius=9,
                base_color=SURFACE,
                hover_color=SURFACE_HI,
                rim_color=BEVEL_LIGHT,
                fg=TEXT_PRIMARY,
                font=("Segoe UI", 8, "bold"),
                parent_bg=BG_DECK,
            )
            btn.pack(side="left", fill="x", expand=True, padx=(0 if idx == 0 else 6, 0))

        # === RECESSED ACTIVITY LOG ===
        log_bevel = tk.Frame(deck, bg=BEVEL_SUBTLE, padx=1, pady=1)
        log_bevel.pack(fill="both", expand=True)
        log_card = tk.Frame(log_bevel, bg=RECESS_BG, padx=12, pady=10)
        log_card.pack(fill="both", expand=True)

        log_hdr = tk.Frame(log_card, bg=RECESS_BG)
        log_hdr.pack(fill="x", pady=(0, 6))
        tk.Label(log_hdr, text="SYSTEM CONSOLE", font=("Consolas", 8, "bold"), bg=RECESS_BG, fg=TEXT_MUTED).pack(side="left")
        tk.Label(
            log_hdr,
            text="Keep app open while browsing • GPS requires browser permission block",
            font=("Segoe UI", 7),
            bg=RECESS_BG,
            fg=TEXT_MUTED,
        ).pack(side="right")

        scroll_wrap = tk.Frame(log_card, bg=RECESS_BG)
        scroll_wrap.pack(fill="both", expand=True)
        scrollbar = tk.Scrollbar(scroll_wrap, bg=SURFACE, troughcolor=RECESS_BG, relief="flat")
        scrollbar.pack(side="right", fill="y")
        self.log_text = tk.Text(
            scroll_wrap,
            height=7,
            bg=RECESS_BG,
            fg="#cbd5e1",
            font=("Consolas", 8),
            relief="flat",
            state="disabled",
            wrap="word",
            yscrollcommand=scrollbar.set,
            insertbackground=LED_CYAN,
        )
        self.log_text.pack(side="left", fill="both", expand=True)
        scrollbar.config(command=self.log_text.yview)

    def _start_queue_poll(self) -> None:
        try:
            while True:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "log":
                    self._append_log(str(payload))
                elif kind == "progress":
                    pct, text = payload  # type: ignore[misc]
                    self.progress_bar["value"] = pct
                    self.progress_label.config(text=text)
                elif kind == "status":
                    text, fg_color, dial_mode = payload  # type: ignore[misc]
                    self.status_pill.config(text=f"  ●  {text}  ", fg=fg_color)
                    self.power_dial.set_mode(dial_mode)
                    draw_globe_emblem(self.globe_canvas, size=44, accent=fg_color)
                elif kind == "ip":
                    info, via_tor = payload  # type: ignore[misc]
                    self._display_ip(info, via_tor=via_tor)
                elif kind == "ip_err":
                    self.ip_label.config(text="Lookup failed", fg=LED_RED)
                    self.loc_label.config(text=f"Error: {payload}")
                    self.leak_badge.config(text="ERROR", bg=LED_RED_DIM, fg=LED_RED)
                elif kind == "connected_state":
                    self._set_connected_state(bool(payload))
                elif kind == "tor_badge":
                    self._refresh_tor_badge()
                elif kind == "bridge_badge":
                    on = bool(payload)
                    self.bridge_badge.config(
                        text=f"BRIDGE: {'ON :8118' if on else 'OFF :8118'}",
                        fg=LED_GREEN_BRIGHT if on else TEXT_MUTED,
                    )
                elif kind == "busy":
                    self.busy = bool(payload)
                elif kind == "error":
                    messagebox.showerror("IP Changer", str(payload))
        except queue.Empty:
            pass
        self.root.after(100, self._start_queue_poll)

    def log(self, msg: str) -> None:
        self.ui_queue.put(("log", msg))

    def _append_log(self, msg: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log_text.config(state="normal")
        self.log_text.insert("end", f"[{stamp}] {msg}\n")
        self.log_text.see("end")
        self.log_text.config(state="disabled")

    def _set_progress(self, pct: float, label: str) -> None:
        self.ui_queue.put(("progress", (pct, label)))

    def _set_status(self, text: str, fg: str, dial_mode: str) -> None:
        self.ui_queue.put(("status", (text, fg, dial_mode)))

    def _refresh_tor_badge(self) -> None:
        if tor_manager.find_tor_exe():
            self.tor_badge.config(text="TOR: INSTALLED", fg=LED_GREEN_BRIGHT)
        else:
            self.tor_badge.config(text="TOR: AUTO-DOWNLOAD", fg=LED_AMBER)

    def _load_saved_target(self) -> None:
        saved = (self.cfg.get("target_country") or "").upper()
        for label, code in COUNTRY_CHOICES:
            if code == saved:
                self.country_var.set(label)
                return

    def _selected_country_code(self) -> str:
        sel = self.country_var.get()
        for label, code in COUNTRY_CHOICES:
            if label == sel:
                return code
        return ""

    def _socks_url(self) -> str:
        tor_cfg = self.cfg.get("tor", {})
        host = tor_cfg.get("socks_host", "127.0.0.1")
        port = int(tor_cfg.get("socks_port", 9050))
        return f"socks5h://{host}:{port}"

    def _set_connected_state(self, is_conn: bool) -> None:
        self.connected = is_conn
        if is_conn:
            self._set_status("PROTECTED", LED_GREEN_BRIGHT, "connected")
        else:
            self._set_status("OFFLINE", TEXT_SECONDARY, "offline")

    def _display_ip(self, info: Dict[str, str], via_tor: bool = False) -> None:
        self.last_ip_info = info
        self.ip_label.config(text=info["ip"], fg=LED_GREEN_BRIGHT if via_tor else LED_CYAN)
        self.loc_label.config(text=f"Location  :  {ipchanger.format_location(info)}")
        extra = "  •  ".join(p for p in (info.get("isp"), info.get("timezone")) if p)
        self.isp_label.config(text=f"ISP / TZ   :  {extra or '—'}")

        home_ip = self.cfg.get("home_ip")
        if home_ip:
            if info["ip"] == home_ip:
                if via_tor:
                    self.leak_badge.config(text="LEAK ALERT", bg=LED_RED_DIM, fg=LED_RED)
                else:
                    self.leak_badge.config(text="DIRECT • HOME", bg=LED_AMBER_DIM, fg=LED_AMBER)
            else:
                self.leak_badge.config(text="SAFE • MASKED", bg=LED_GREEN_DIM, fg=LED_GREEN_BRIGHT)
        else:
            tag = "TOR EXIT" if via_tor else "DIRECT IP"
            self.leak_badge.config(text=tag, bg=LED_GREEN_DIM if via_tor else "#151b26", fg=LED_GREEN_BRIGHT if via_tor else TEXT_SECONDARY)

    def check_ip_async(self, use_tor_if_connected: bool = True) -> None:
        def worker() -> None:
            tor_live = use_tor_if_connected and (self.connected or ipchanger.tor_is_listening(self.cfg))
            proxy_url = self._socks_url() if tor_live else None
            try:
                info = ipchanger.fetch_ip_info(proxy_url=proxy_url, timeout=15)
                self.ui_queue.put(("ip", (info, tor_live)))
                self.log(f"IP ({'Tor' if tor_live else 'Direct'}): {info['ip']} — {ipchanger.format_location(info)}")
            except RuntimeError as exc:
                self.ui_queue.put(("ip_err", str(exc)))
                self.log(f"IP check failed: {exc}")

        threading.Thread(target=worker, daemon=True).start()

    def _on_connect_toggle(self) -> None:
        if self.busy:
            return
        if self.connected or self.tor.is_running():
            self._disconnect()
        else:
            self._connect()

    def _connect(self) -> None:
        self.busy = True
        self.cancel_event.clear()
        cc = self._selected_country_code() or None
        self.cfg["target_country"] = cc
        ipchanger.save_config(self.cfg)
        tor_cfg = self.cfg.get("tor", {})
        socks_port = int(tor_cfg.get("socks_port", 9050))
        control_port = int(tor_cfg.get("control_port", 9051))

        def worker() -> None:
            try:
                tor_exe = tor_manager.find_tor_exe()
                if not tor_exe:
                    self._set_status("DOWNLOADING", LED_CYAN, "downloading")
                    self.log("Tor not found — downloading official Tor Expert Bundle...")
                    tor_exe = tor_manager.download_and_install_tor(
                        progress_cb=self._set_progress,
                        log_cb=self.log,
                        cancel_event=self.cancel_event,
                    )
                    self.ui_queue.put(("tor_badge", None))

                self._set_status("CONNECTING", LED_AMBER, "connecting")
                self._set_progress(5, "Starting Tor daemon...")
                torrc_path = tor_manager.write_runtime_torrc(
                    country_code=cc,
                    socks_port=socks_port,
                    control_port=control_port,
                )

                if not self.cfg.get("home_ip"):
                    try:
                        direct = ipchanger.fetch_ip_info(timeout=8)
                        self.cfg["home_ip"] = direct["ip"]
                        ipchanger.save_config(self.cfg)
                        self.log(f"Auto-saved home IP for leak protection: {direct['ip']}")
                    except Exception:
                        pass

                ready = threading.Event()
                self.tor.start(
                    tor_exe=tor_exe,
                    torrc_path=torrc_path,
                    progress_cb=self._set_progress,
                    log_cb=self.log,
                    ready_event=ready,
                )

                waited = 0.0
                while waited < 90.0:
                    if ready.is_set():
                        break
                    if not self.tor.is_running():
                        raise RuntimeError(self.tor.last_error or "Tor process stopped unexpectedly.")
                    time.sleep(0.5)
                    waited += 0.5

                if not ready.is_set():
                    raise RuntimeError("Tor bootstrap timed out after 90s. Check your connection.")

                if self.sys_proxy_var.get():
                    bridge_port = self.http_bridge.start()
                    hp = f"127.0.0.1:{bridge_port}"
                    ipchanger.set_windows_proxy(True, hp)
                    self.proxy_applied_by_app = True
                    self.ui_queue.put(("bridge_badge", True))
                    self.log(f"HTTP->Tor bridge ON ({hp}) & Windows System Proxy enabled!")
                    self.log("TIP: Click 'RESTART CHROME' so open tabs immediately use the new IP.")

                self.ui_queue.put(("connected_state", True))
                self._set_progress(100, "Connected — Network routed through Tor")

                try:
                    info = ipchanger.fetch_ip_info(proxy_url=self._socks_url(), timeout=15)
                    self.ui_queue.put(("ip", (info, True)))
                    self.log(f"Exit IP active: {info['ip']} ({ipchanger.format_location(info)})")
                except RuntimeError as exc:
                    self.log(f"Connected, IP check failed: {exc}")
            except Exception as exc:
                self.http_bridge.stop()
                self.ui_queue.put(("bridge_badge", False))
                self.tor.stop()
                self.ui_queue.put(("connected_state", False))
                self._set_progress(0, "Connection failed")
                self.log(f"Connect error: {exc}")
                self.ui_queue.put(("error", f"Could not connect to Tor:\n{exc}"))
            finally:
                self.ui_queue.put(("busy", False))

        threading.Thread(target=worker, daemon=True).start()

    def _disconnect(self) -> None:
        self.log("Disconnecting Tor & disabling system proxy...")
        self.http_bridge.stop()
        self.ui_queue.put(("bridge_badge", False))
        self.tor.stop()
        if self.proxy_applied_by_app:
            ipchanger.set_windows_proxy(False)
            self.proxy_applied_by_app = False
        self._set_connected_state(False)
        self._set_progress(0, "Disconnected — Direct connection active")
        self.check_ip_async(use_tor_if_connected=False)

    def _on_country_selected(self, _event=None) -> None:
        cc = self._selected_country_code()
        self.cfg["target_country"] = cc or None
        ipchanger.save_config(self.cfg)
        label = self.country_var.get()
        self.log(f"Target exit country set to: {label}")

        if self.connected and ipchanger.tor_control_is_listening(self.cfg):
            def worker() -> None:
                try:
                    cmds = (
                        [f"SETCONF ExitNodes={{{cc.lower()}}} StrictNodes=1", "SIGNAL NEWNYM"]
                        if cc
                        else ["RESETCONF ExitNodes StrictNodes", "SIGNAL NEWNYM"]
                    )
                    ipchanger.tor_control_send(self.cfg, cmds)
                    self._set_progress(50, f"Switching exit to {label}...")
                    time.sleep(3)
                    info = ipchanger.fetch_ip_info(proxy_url=self._socks_url(), timeout=15)
                    self.ui_queue.put(("ip", (info, True)))
                    self._set_progress(100, f"Exit active: {info['ip']} ({info.get('country_code', '??')})")
                    self.log(f"Switched exit IP -> {info['ip']} ({ipchanger.format_location(info)})")
                except Exception as exc:
                    self.log(f"Country switch failed: {exc}")

            threading.Thread(target=worker, daemon=True).start()

    def _on_rotate(self) -> None:
        if self.busy:
            return
        if not self.connected and not ipchanger.tor_control_is_listening(self.cfg):
            self.log("Not connected yet — starting Tor...")
            self._connect()
            return

        before = self.last_ip_info

        def worker() -> None:
            try:
                self._set_progress(40, "Rotating Tor circuit (NEWNYM)...")
                ipchanger.tor_control_send(self.cfg, ["SIGNAL NEWNYM"])
                time.sleep(3.5)
                after = ipchanger.fetch_ip_info(proxy_url=self._socks_url(), timeout=15)
                self.ui_queue.put(("ip", (after, True)))
                if before and before["ip"] != after["ip"]:
                    self.log(f"ROTATED: {before['ip']} -> {after['ip']} ({ipchanger.format_location(after)})")
                    self._set_progress(100, f"Rotated! New IP: {after['ip']}")
                else:
                    self.log(f"Circuit refreshed (current IP: {after['ip']}).")
                    self._set_progress(100, f"Current IP: {after['ip']}")
            except Exception as exc:
                self.log(f"Rotate failed: {exc}")
                self._set_progress(0, "Rotate failed")

        threading.Thread(target=worker, daemon=True).start()

    def _find_chrome(self) -> Optional[str]:
        candidates = [
            shutil.which("chrome"),
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        ]
        for c in candidates:
            if c and Path(c).is_file():
                return c
        return None

    def _on_restart_chrome(self) -> None:
        chrome = self._find_chrome()
        if not chrome:
            messagebox.showerror("IP Changer", "Google Chrome tidak ditemukan di PC ini.")
            return

        def worker() -> None:
            self.log("Restarting regular Chrome to flush old QUIC/keep-alive sockets...")
            try:
                subprocess.run(
                    ["taskkill", "/IM", "chrome.exe", "/F"],
                    capture_output=True,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
            except Exception:
                pass
            time.sleep(1.0)
            try:
                subprocess.Popen([chrome, "--restore-last-session"])
                self.log("Chrome restarted cleanly (previous tabs restored on active proxy).")
            except Exception as exc:
                self.log(f"Failed to relaunch Chrome: {exc}")

        threading.Thread(target=worker, daemon=True).start()

    def _on_open_extension_folder(self) -> None:
        ext_dir = ipchanger.BASE_DIR / "chrome_extension"
        ext_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(ext_dir))  # type: ignore[attr-defined]
        except Exception as exc:
            self.log(f"Could not open extension folder: {exc}")
        self.log("Optional Chrome Extension: chrome://extensions -> Developer mode -> Load unpacked")

    def _on_open_protected_browser(self) -> None:
        if not self.connected and not ipchanger.tor_is_listening(self.cfg):
            messagebox.showinfo("IP Changer", "Klik power dial CONNECT dulu sampai status PROTECTED.")
            return
        browser = self._find_chrome() or shutil.which("msedge") or r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
        if not browser or not Path(browser).is_file():
            messagebox.showerror("IP Changer", "Chrome / Edge tidak ditemukan.")
            return
        tor_cfg = self.cfg.get("tor", {})
        socks_host = tor_cfg.get("socks_host", "127.0.0.1")
        socks_port = int(tor_cfg.get("socks_port", 9050))
        profile_dir = ipchanger.BASE_DIR / "browser_profile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        subprocess.Popen([
            browser,
            f"--proxy-server=socks5://{socks_host}:{socks_port}",
            "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1",
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "https://check.torproject.org",
            "https://whereami.com",
        ])
        self.log(f"Launched Protected Browser via Tor SOCKS5 ({socks_host}:{socks_port}).")

    def _toggle_auto_rotate(self) -> None:
        if self.auto_rotate_job:
            self.root.after_cancel(self.auto_rotate_job)
            self.auto_rotate_job = None
        if self.auto_rot_var.get():
            self._schedule_auto_rotate()
            self.log(f"Auto-rotate ENABLED (every {self.auto_min_var.get()} min).")
        else:
            self.log("Auto-rotate DISABLED.")

    def _schedule_auto_rotate(self) -> None:
        if not self.auto_rot_var.get():
            return
        try:
            mins = max(1, int(self.auto_min_var.get()))
        except ValueError:
            mins = 5

        def tick() -> None:
            if self.connected and self.auto_rot_var.get():
                self.log(f"Auto-rotate timer ({mins} min) fired.")
                self._on_rotate()
            if self.auto_rot_var.get():
                self._schedule_auto_rotate()

        self.auto_rotate_job = self.root.after(mins * 60 * 1000, tick)

    def _on_save_home(self) -> None:
        def worker() -> None:
            try:
                info = ipchanger.fetch_ip_info(proxy_url=None, timeout=10)
                self.cfg["home_ip"] = info["ip"]
                ipchanger.save_config(self.cfg)
                self.log(f"Saved home IP: {info['ip']} ({ipchanger.format_location(info)})")
                if not self.connected:
                    self.ui_queue.put(("ip", (info, False)))
            except Exception as exc:
                self.log(f"Failed to save home IP: {exc}")

        threading.Thread(target=worker, daemon=True).start()

    def _on_reset_proxy(self) -> None:
        ipchanger.set_windows_proxy(False)
        self.proxy_applied_by_app = False
        self.ui_queue.put(("bridge_badge", False))
        self.log("Windows system proxy RESET (disabled).")

    def _on_close(self) -> None:
        self.cancel_event.set()
        if self.auto_rotate_job:
            try:
                self.root.after_cancel(self.auto_rotate_job)
            except Exception:
                pass
        self.http_bridge.stop()
        if self.tor.is_running():
            self.tor.stop()
        if self.proxy_applied_by_app:
            try:
                ipchanger.set_windows_proxy(False)
            except Exception:
                pass
        self.root.destroy()


def main() -> int:
    try:
        root = tk.Tk()
        root.deiconify()
        root.lift()
        IPChangerApp(root)
        root.mainloop()
        return 0
    except Exception as exc:
        import traceback

        err = traceback.format_exc()
        try:
            (ipchanger.BASE_DIR / "app_error.log").write_text(err, encoding="utf-8")
        except Exception:
            pass
        try:
            messagebox.showerror("IP Changer Error", f"Failed to start IP Changer:\n{exc}\n\nDetails saved to app_error.log")
        except Exception:
            pass
        print(err)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
