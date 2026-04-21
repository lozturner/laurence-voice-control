"""
CRAB — System tray voice control.
Lives in your notification area as a little crab icon.
Left-click  → listen → confirm → execute.
Right-click → menu (settings, signatures, commands, quit).
All tuning via crab_settings.ini (editable or via Settings UI).
"""
import threading
import sys
import os
import ctypes
import subprocess
import tkinter as tk
from tkinter import ttk
import time
import winsound

from PIL import Image, ImageDraw, ImageFont
import pystray

from settings_manager import settings, Settings
from voice_listener import VoiceListener
from voice_commands import match_command, build_action, COMMANDS
from voice_signatures import SignatureBank
from executor import execute_action
from breadcrumbs import start_session, log_command

# ─── Single-instance guard ───

_MUTEX_NAME = "Global\\CrabVoiceControl_SingleInstance"
_mutex_handle = None


def _acquire_single_instance():
    global _mutex_handle
    _mutex_handle = ctypes.windll.kernel32.CreateMutexW(None, True, _MUTEX_NAME)
    if ctypes.windll.kernel32.GetLastError() == 183:
        ctypes.windll.kernel32.CloseHandle(_mutex_handle)
        _mutex_handle = None
        print("Crab is already running. Only one instance allowed.")
        sys.exit(0)


# ─── Tray icons ───

def _render_emoji_icon(bg_color, ring_color=None, size=256):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = 8
    d.ellipse([pad, pad, size - pad, size - pad], fill=bg_color)
    if ring_color:
        d.ellipse([pad, pad, size - pad, size - pad], outline=ring_color, width=8)

    crab = "\U0001F980"
    font = None
    for fp in ["C:/Windows/Fonts/seguiemj.ttf", "C:/Windows/Fonts/seguisym.ttf",
               "C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf"]:
        try:
            font = ImageFont.truetype(fp, int(size * 0.55))
            break
        except (OSError, IOError):
            continue
    if font is None:
        font = ImageFont.load_default()
        crab = "C"

    bbox = d.textbbox((0, 0), crab, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tx = (size - tw) // 2 - bbox[0]
    ty = (size - th) // 2 - bbox[1] - int(size * 0.02)
    d.text((tx, ty), crab, font=font, embedded_color=True)
    return img


# ─── Main App ───

class CrabTray:
    def __init__(self):
        self.state = "idle"
        self.session = start_session()
        self.signature_bank = SignatureBank()

        self.listener = VoiceListener(
            on_result=self._on_voice_result,
            on_error=self._on_voice_error,
            on_status=self._on_voice_status,
        )

        self._last_text = ""
        self._last_confidence = 0.0
        self._last_command = None
        self._last_arg = None

        icon_size = settings.get("ui", "icon_size", 256)
        self._icon_idle = _render_emoji_icon("#1a1a2e", size=icon_size)
        self._icon_listen = _render_emoji_icon("#1a1a2e", ring_color="#e94560", size=icon_size)
        self._icon_process = _render_emoji_icon("#1a1a2e", ring_color="#ffd700", size=icon_size)

        self._tk_root = None
        self._popup = None

        self.tray = pystray.Icon(
            "crab", self._icon_idle,
            "Crab Voice Control \u2014 click to listen",
            menu=self._build_menu(),
        )
        self.tray.default_action = self._on_tray_click

    def _build_menu(self):
        # Build "Run Command >" submenu with all registered commands
        cmd_items = []
        for cmd in COMMANDS:
            # Capture cmd in closure properly
            phrase = cmd["phrase"]
            needs_arg = cmd.get("needs_arg", False)
            if not needs_arg:
                cmd_items.append(
                    pystray.MenuItem(phrase, self._make_cmd_runner(cmd))
                )

        # Dynamic commands (open <app>, close <window>) go in a separate sub
        dynamic_items = [
            pystray.MenuItem(
                "Open app...", lambda icon, item: self._prompt_and_run_dynamic("open")),
            pystray.MenuItem(
                "Close window...", lambda icon, item: self._prompt_and_run_dynamic("close")),
        ]

        return pystray.Menu(
            pystray.MenuItem("Listen", self._on_tray_click, default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Run Command", pystray.Menu(*cmd_items)),
            pystray.MenuItem("Open / Close...", pystray.Menu(*dynamic_items)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Settings", self._open_settings),
            pystray.MenuItem("Record Voice Signatures", self._open_signature_recorder),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Open INI file", self._open_ini_file),
            pystray.MenuItem("Quit", self._quit),
        )

    def _make_cmd_runner(self, cmd):
        """Create a callback that executes a specific command from the menu."""
        def _run(icon, item):
            if settings.dry_run:
                self.tray.notify("Dry run", f"Would execute: {cmd['phrase']}")
                return
            action = build_action(cmd)
            result = execute_action(action)
            plan = {
                "understanding": f"Menu command: {cmd['phrase']}",
                "chain_of_thought": "Executed directly from tray right-click menu",
                "actions": [action],
                "summary": action["description"],
            }
            log_command(self.session, f"[menu] {cmd['phrase']}", plan, True, result)
            if result.get("status") == "success":
                self.tray.notify("Done", cmd["phrase"])
            else:
                self.tray.notify("Error", result.get("message", "")[:100])
        return _run

    def _prompt_and_run_dynamic(self, cmd_type):
        """Show a small input dialog for dynamic commands like 'open <app>'."""
        self._ensure_tk()
        self._tk_root.after(0, self._create_dynamic_prompt, cmd_type)

    def _create_dynamic_prompt(self, cmd_type):
        if self._popup:
            try:
                self._popup.destroy()
            except Exception:
                pass

        win = tk.Toplevel(self._tk_root)
        win.title(f"Crab \u2014 {cmd_type.title()}")
        win.attributes("-topmost", True)
        win.configure(bg="#16213e")
        win.resizable(False, False)
        self._popup = win

        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        win.geometry(f"+{sw - 340}+{sh - 200}")

        label = "App name:" if cmd_type == "open" else "Window title:"
        tk.Label(win, text=label, font=("Consolas", 10),
                 bg="#16213e", fg="#a0a0a0").pack(padx=15, pady=(10, 4), anchor="w")

        entry_var = tk.StringVar()
        entry = tk.Entry(win, textvariable=entry_var, font=("Consolas", 12),
                         bg="#0f3460", fg="white", insertbackground="white",
                         relief="flat", width=25)
        entry.pack(padx=15, pady=(0, 8))
        entry.focus_set()

        def _go(event=None):
            arg = entry_var.get().strip()
            if not arg:
                return
            win.destroy()
            self._popup = None
            # Find the matching command template
            cmd, _, _ = match_command(f"{cmd_type} {arg}")
            if cmd:
                action = build_action(cmd, arg)
                if not settings.dry_run:
                    result = execute_action(action)
                    log_command(self.session, f"[menu] {cmd_type} {arg}",
                                {"understanding": f"{cmd_type} {arg}", "actions": [action],
                                 "chain_of_thought": "from menu prompt", "summary": action["description"]},
                                True, result)
                    self.tray.notify("Done" if result.get("status") == "success" else "Error",
                                     f"{cmd_type} {arg}")
                else:
                    self.tray.notify("Dry run", f"Would {cmd_type}: {arg}")

        entry.bind("<Return>", _go)
        tk.Button(win, text="\u2713 Go", font=("Consolas", 10, "bold"),
                  bg="#00ff88", fg="#1a1a2e", width=8, relief="flat", cursor="hand2",
                  command=_go).pack(pady=(0, 10))

    # ─── Tray click → listen ───

    def _beep(self, freq=800, duration=120):
        """Short beep for audio feedback. Non-blocking."""
        threading.Thread(target=winsound.Beep, args=(freq, duration), daemon=True).start()

    def _on_tray_click(self, icon=None, item=None):
        if self.state != "idle":
            return
        self.state = "listening"
        self.tray.icon = self._icon_listen
        self.tray.title = "Crab \u2014 Listening..."
        self.tray.notify("Listening", "Speak now...")
        self._beep(800, 120)  # short high beep = "I'm listening"
        self.listener.listen_once()

    # ─── Voice callbacks ───

    def _on_voice_status(self, status):
        if status == "speak_now":
            self.tray.title = "Crab \u2014 Speak now!"
        elif status == "processing":
            self.tray.icon = self._icon_process
            self.tray.title = "Crab \u2014 Processing..."
            self._beep(600, 80)  # lower beep = "got it, thinking"

    def _on_voice_result(self, text, confidence, audio_data):
        self._last_text = text
        self._last_confidence = confidence

        cmd, cmd_score, arg = match_command(text)

        if (not text or confidence < settings.get("signatures", "fallback_threshold", 0.5)):
            if settings.get("signatures", "enabled", True) and self.signature_bank.get_recorded_phrases():
                sig_phrase, sig_score = self.signature_bank.match(
                    audio_data,
                    threshold=settings.get("signatures", "match_threshold", 0.55),
                )
                if sig_phrase and sig_score > cmd_score:
                    cmd, _, arg = match_command(sig_phrase)
                    cmd_score = sig_score
                    text = sig_phrase
                    self._last_text = text

        self._last_command = cmd
        self._last_arg = arg

        auto_threshold = settings.get("confirmation", "auto_execute_above", 1.0)
        require = settings.get("confirmation", "require_confirmation", True)

        if not require and cmd and cmd_score >= auto_threshold:
            self._execute_directly(cmd, arg, text)
        else:
            self._show_popup("confirm", text=text, confidence=confidence,
                             command=cmd, cmd_score=cmd_score, arg=arg)

    def _on_voice_error(self, error_type, message):
        self.tray.icon = self._icon_idle
        self.tray.title = "Crab Voice Control \u2014 click to listen"
        self.state = "idle"
        self._show_popup("error", message=message)

    def _execute_directly(self, command, arg, text):
        """Auto-execute without confirmation popup."""
        if settings.dry_run:
            self.tray.notify("Dry run", f"Would execute: {command['phrase']}")
            self._reset_idle()
            return

        action = build_action(command, arg)
        result = execute_action(action)
        plan = {
            "understanding": f"Voice command: {text}",
            "chain_of_thought": f"Auto-executed '{command['phrase']}' (above threshold)",
            "actions": [action],
            "summary": action["description"],
        }
        log_command(self.session, text, plan, True, result)
        self.listener.update_training_sample(text, command["phrase"], True)

        if result.get("status") == "success":
            self.tray.notify("Done", command["phrase"] + (f" {arg}" if arg else ""))
        else:
            self.tray.notify("Error", result.get("message", "")[:100])
        threading.Timer(2.0, self._reset_idle).start()

    # ─── Popup system ───

    def _ensure_tk(self):
        if self._tk_root is None:
            ready = threading.Event()

            def _tk_thread():
                self._tk_root = tk.Tk()
                self._tk_root.withdraw()
                ready.set()
                self._tk_root.mainloop()

            t = threading.Thread(target=_tk_thread, daemon=True)
            t.start()
            ready.wait(timeout=5)

    def _show_popup(self, kind, **kwargs):
        self._ensure_tk()
        self._tk_root.after(0, self._create_popup, kind, kwargs)

    def _create_popup(self, kind, kwargs):
        if self._popup:
            try:
                self._popup.destroy()
            except Exception:
                pass

        dispatch = {
            "confirm": self._create_confirm_popup,
            "error": self._create_error_popup,
            "signature": self._create_signature_popup,
            "commands": self._create_command_popup,
            "settings": self._create_settings_popup,
        }
        handler = dispatch.get(kind)
        if handler:
            handler(**kwargs)

    # ─── Confirmation popup ───

    def _create_confirm_popup(self, text, confidence, command, cmd_score, arg):
        self.state = "confirming"
        self.tray.icon = self._icon_process
        self.tray.title = "Crab \u2014 Confirm command?"

        win = tk.Toplevel(self._tk_root)
        win.title("Crab \u2014 Voice Command")
        win.attributes("-topmost", True)
        win.configure(bg="#16213e")
        win.resizable(False, False)
        self._popup = win

        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        pos = settings.get("ui", "popup_position", "tray")
        if pos == "center":
            win.geometry(f"+{sw // 2 - 180}+{sh // 2 - 120}")
        else:
            win.geometry(f"+{sw - 380}+{sh - 300}")

        header = tk.Frame(win, bg="#1a1a2e", padx=10, pady=6)
        header.pack(fill="x")
        tk.Label(header, text="\U0001F980", font=("Segoe UI Emoji", 16),
                 bg="#1a1a2e").pack(side="left")
        tk.Label(header, text="  I heard you say:", font=("Consolas", 10),
                 bg="#1a1a2e", fg="#a0a0a0").pack(side="left")

        heard = text if text else "(nothing detected)"
        tk.Label(win, text=f'"{heard}"', font=("Consolas", 14, "bold"),
                 bg="#16213e", fg="white", wraplength=320, justify="left",
                 ).pack(padx=15, pady=(8, 4), anchor="w")

        conf_color = "#00ff88" if confidence > 0.7 else "#ffd700" if confidence > 0.4 else "#e94560"
        tk.Label(win, text=f"Confidence: {confidence:.0%}",
                 font=("Consolas", 9), bg="#16213e", fg=conf_color).pack(padx=15, anchor="w")

        if command:
            cmd_label = command["phrase"] + (f"  \u2192  {arg}" if arg else "")
            mc = "#00ff88" if cmd_score > 0.8 else "#ffd700" if cmd_score > 0.6 else "#e94560"
            tk.Frame(win, bg="#0f3460", height=1).pack(fill="x", padx=15, pady=6)
            tk.Label(win, text=f"Command:  {cmd_label}",
                     font=("Consolas", 11, "bold"), bg="#16213e", fg=mc).pack(padx=15, anchor="w")
            action = build_action(command, arg)
            ps = str(action.get("payload", {}))
            if len(ps) > 80:
                ps = ps[:77] + "..."
            tk.Label(win, text=f"[{action['type']}]  {ps}",
                     font=("Consolas", 8), bg="#16213e", fg="#666",
                     wraplength=320, justify="left").pack(padx=15, pady=(2, 0), anchor="w")
        else:
            tk.Frame(win, bg="#0f3460", height=1).pack(fill="x", padx=15, pady=6)
            tk.Label(win, text="No matching command found",
                     font=("Consolas", 10), bg="#16213e", fg="#e94560").pack(padx=15, anchor="w")

        btn = tk.Frame(win, bg="#16213e")
        btn.pack(padx=15, pady=12, fill="x")

        if command:
            tk.Button(btn, text="\u2713 Execute", font=("Consolas", 10, "bold"),
                      bg="#00ff88", fg="#1a1a2e", width=10, relief="flat", cursor="hand2",
                      command=lambda: self._do_execute(command, arg, text, win),
                      ).pack(side="left", padx=(0, 6))

        tk.Button(btn, text="\u2717 Cancel", font=("Consolas", 10, "bold"),
                  bg="#e94560", fg="white", width=10, relief="flat", cursor="hand2",
                  command=lambda: self._do_cancel(win)).pack(side="left", padx=(0, 6))

        tk.Button(btn, text="\u21bb Retry", font=("Consolas", 10, "bold"),
                  bg="#0f3460", fg="white", width=8, relief="flat", cursor="hand2",
                  command=lambda: self._do_retry(win)).pack(side="left")

        timeout_s = settings.get("confirmation", "popup_timeout_seconds", 15)
        win.after(timeout_s * 1000, lambda: self._do_cancel(win))
        win.lift()
        win.focus_force()

    def _do_execute(self, command, arg, text, win):
        try:
            win.destroy()
        except Exception:
            pass
        self._popup = None
        self.tray.title = "Crab \u2014 Executing..."

        self.listener.update_training_sample(text, command["phrase"], True)

        if settings.dry_run:
            self.tray.notify("Dry run", f"Would execute: {command['phrase']}")
            self._reset_idle()
            return

        action = build_action(command, arg)
        result = execute_action(action)
        plan = {
            "understanding": f"Voice command: {text}",
            "chain_of_thought": f"Matched to '{command['phrase']}' via crab tray",
            "actions": [action],
            "summary": action["description"],
        }
        log_command(self.session, text, plan, True, result)

        if result.get("status") == "success":
            self.tray.notify("Done", command["phrase"] + (f" {arg}" if arg else ""))
        else:
            self.tray.notify("Error", result.get("message", "")[:100])
        threading.Timer(2.0, self._reset_idle).start()

    def _do_cancel(self, win):
        try:
            win.destroy()
        except Exception:
            pass
        self._popup = None
        self.listener.update_training_sample(self._last_text, None, False)
        self._reset_idle()

    def _do_retry(self, win):
        try:
            win.destroy()
        except Exception:
            pass
        self._popup = None
        self._reset_idle()
        self._on_tray_click()

    def _reset_idle(self):
        self.state = "idle"
        self.tray.icon = self._icon_idle
        self.tray.title = "Crab Voice Control \u2014 click to listen"

    # ─── Error popup ───

    def _create_error_popup(self, message="Unknown error"):
        win = tk.Toplevel(self._tk_root)
        win.title("Crab \u2014 Error")
        win.attributes("-topmost", True)
        win.configure(bg="#16213e")
        self._popup = win
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        win.geometry(f"+{sw - 320}+{sh - 180}")
        tk.Label(win, text="\U0001F980  Error", font=("Consolas", 12, "bold"),
                 bg="#16213e", fg="#e94560").pack(padx=15, pady=(10, 5))
        tk.Label(win, text=message, font=("Consolas", 9),
                 bg="#16213e", fg="#ff8888", wraplength=260).pack(padx=15, pady=(0, 10))
        tk.Button(win, text="OK", font=("Consolas", 9), bg="#0f3460", fg="white",
                  relief="flat", command=win.destroy).pack(pady=(0, 10))
        win.after(5000, win.destroy)

    # ─── Settings UI ───

    def _open_settings(self, icon=None, item=None):
        self._show_popup("settings")

    def _create_settings_popup(self):
        settings.reload()

        win = tk.Toplevel(self._tk_root)
        win.title("Crab \u2014 Settings")
        win.attributes("-topmost", True)
        win.configure(bg="#16213e")
        win.geometry("480x620")
        self._popup = win

        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        win.geometry(f"480x620+{sw - 520}+{sh - 700}")

        # Title bar
        header = tk.Frame(win, bg="#1a1a2e", padx=10, pady=6)
        header.pack(fill="x")
        tk.Label(header, text="\U0001F980  Crab Settings", font=("Consolas", 12, "bold"),
                 bg="#1a1a2e", fg="white").pack(side="left")
        tk.Button(header, text="Open INI", font=("Consolas", 8), bg="#0f3460", fg="#a0a0a0",
                  relief="flat", cursor="hand2",
                  command=self._open_ini_file).pack(side="right")

        # Notebook (tabs)
        style = ttk.Style()
        style.theme_use("default")
        style.configure("TNotebook", background="#16213e", borderwidth=0)
        style.configure("TNotebook.Tab", background="#0f3460", foreground="white",
                        padding=[10, 4], font=("Consolas", 9))
        style.map("TNotebook.Tab", background=[("selected", "#e94560")])
        style.configure("TFrame", background="#16213e")

        nb = ttk.Notebook(win, style="TNotebook")
        nb.pack(fill="both", expand=True, padx=8, pady=4)

        # Track all widget vars so we can save
        self._setting_vars = {}

        # Build a tab per section
        section_labels = {
            "audio": "Audio",
            "detection": "Detection",
            "recognition": "STT Engine",
            "latency": "Latency",
            "confirmation": "Confirm",
            "signatures": "Signatures",
            "training": "Training",
            "ui": "UI",
            "debug": "Debug",
        }

        section_tooltips = {
            "audio.device_index": "Mic device index (-1 = default)",
            "audio.sample_rate": "Sample rate (Hz). 16000 for speech.",
            "audio.chunk_size": "Frames per read. Lower = less latency.",
            "audio.channels": "1 = mono, 2 = stereo",
            "audio.bit_depth": "16 or 32 bit",
            "detection.energy_threshold": "RMS level to detect speech. 0 = auto.",
            "detection.silence_timeout_ms": "Silence before stop (ms)",
            "detection.max_listen_seconds": "Max listen duration (s)",
            "detection.pre_speech_buffer_ms": "Pre-speech buffer (ms)",
            "detection.min_speech_ms": "Min speech length (ms)",
            "recognition.engine": "google, whisper",
            "recognition.language": "BCP-47 code (en-GB, en-US)",
            "recognition.whisper_model": "tiny, base, small, medium, large",
            "latency.ambient_calibration_ms": "Noise calibration time (ms). 0 = skip.",
            "latency.stream_start_delay_ms": "Hardware settle delay (ms)",
            "latency.result_timeout_ms": "Max STT wait (ms)",
            "confirmation.auto_execute_above": "Auto-run above this confidence (1.0 = never)",
            "confirmation.popup_timeout_seconds": "Popup auto-close (s)",
            "confirmation.require_confirmation": "Always show popup",
            "signatures.enabled": "Use voice signatures fallback",
            "signatures.fallback_threshold": "STT confidence below this triggers signatures",
            "signatures.match_threshold": "Min signature match score",
            "signatures.dtw_window": "DTW constraint (0 = unconstrained)",
            "training.save_audio": "Save WAV for each attempt",
            "training.save_metadata": "Save JSON metadata",
            "training.max_samples": "Max samples to keep (0 = unlimited)",
            "ui.icon_size": "Tray icon render size (px)",
            "ui.notification_duration_ms": "Toast notification time (ms)",
            "ui.popup_position": "tray or center",
            "debug.verbose": "Print detailed logs",
            "debug.log_audio_levels": "Print real-time RMS",
            "debug.dry_run": "Don't execute, just confirm",
        }

        for section in settings.all_sections():
            label = section_labels.get(section, section.title())
            tab = ttk.Frame(nb, style="TFrame")
            nb.add(tab, text=label)

            # Scrollable frame
            canvas = tk.Canvas(tab, bg="#16213e", highlightthickness=0)
            scrollbar = tk.Scrollbar(tab, orient="vertical", command=canvas.yview)
            inner = tk.Frame(canvas, bg="#16213e")
            inner.bind("<Configure>", lambda e, c=canvas: c.configure(scrollregion=c.bbox("all")))
            canvas.create_window((0, 0), window=inner, anchor="nw")
            canvas.configure(yscrollcommand=scrollbar.set)
            canvas.pack(side="left", fill="both", expand=True)
            scrollbar.pack(side="right", fill="y")

            items = settings.all_in_section(section)
            for row_idx, (key, value) in enumerate(items.items()):
                lookup = f"{section}.{key}"
                tooltip = section_tooltips.get(lookup, "")

                # Label
                lbl_text = key.replace("_", " ").title()
                lbl = tk.Label(inner, text=lbl_text, font=("Consolas", 9),
                               bg="#16213e", fg="#ccc", anchor="w")
                lbl.grid(row=row_idx, column=0, sticky="w", padx=(10, 5), pady=3)

                if tooltip:
                    tip = tk.Label(inner, text=tooltip, font=("Consolas", 7),
                                   bg="#16213e", fg="#666", anchor="w")
                    tip.grid(row=row_idx, column=2, sticky="w", padx=(5, 10), pady=3)

                # Input widget — type-aware
                if isinstance(value, bool):
                    var = tk.BooleanVar(value=value)
                    cb = tk.Checkbutton(inner, variable=var, bg="#16213e", fg="white",
                                        selectcolor="#0f3460", activebackground="#16213e",
                                        font=("Consolas", 9))
                    cb.grid(row=row_idx, column=1, sticky="w", padx=5, pady=3)
                elif isinstance(value, int):
                    var = tk.StringVar(value=str(value))
                    e = tk.Entry(inner, textvariable=var, font=("Consolas", 9), width=10,
                                 bg="#0f3460", fg="white", insertbackground="white", relief="flat")
                    e.grid(row=row_idx, column=1, sticky="w", padx=5, pady=3)
                elif isinstance(value, float):
                    var = tk.StringVar(value=str(value))
                    e = tk.Entry(inner, textvariable=var, font=("Consolas", 9), width=10,
                                 bg="#0f3460", fg="white", insertbackground="white", relief="flat")
                    e.grid(row=row_idx, column=1, sticky="w", padx=5, pady=3)
                else:
                    var = tk.StringVar(value=str(value))
                    e = tk.Entry(inner, textvariable=var, font=("Consolas", 9), width=18,
                                 bg="#0f3460", fg="white", insertbackground="white", relief="flat")
                    e.grid(row=row_idx, column=1, sticky="w", padx=5, pady=3)

                self._setting_vars[lookup] = (var, type(value))

        # Bottom buttons
        btn_frame = tk.Frame(win, bg="#1a1a2e", pady=8)
        btn_frame.pack(fill="x")

        tk.Button(btn_frame, text="\u2713 Save", font=("Consolas", 10, "bold"),
                  bg="#00ff88", fg="#1a1a2e", width=10, relief="flat", cursor="hand2",
                  command=lambda: self._save_settings(win)).pack(side="left", padx=(15, 6))

        tk.Button(btn_frame, text="\u21bb Reload", font=("Consolas", 10, "bold"),
                  bg="#ffd700", fg="#1a1a2e", width=10, relief="flat", cursor="hand2",
                  command=lambda: self._reload_settings_ui(win)).pack(side="left", padx=(0, 6))

        tk.Button(btn_frame, text="\u2717 Close", font=("Consolas", 10, "bold"),
                  bg="#e94560", fg="white", width=10, relief="flat", cursor="hand2",
                  command=win.destroy).pack(side="left")

        # INI path display
        tk.Label(win, text=settings.ini_path(), font=("Consolas", 7),
                 bg="#16213e", fg="#444").pack(pady=(0, 4))

        win.lift()
        win.focus_force()

    def _save_settings(self, win):
        """Write all UI values back to the INI file."""
        for lookup, (var, orig_type) in self._setting_vars.items():
            section, key = lookup.split(".", 1)
            raw = var.get()
            if orig_type is bool:
                settings.set(section, key, raw)
            elif orig_type is int:
                try:
                    settings.set(section, key, int(raw))
                except ValueError:
                    pass
            elif orig_type is float:
                try:
                    settings.set(section, key, float(raw))
                except ValueError:
                    pass
            else:
                settings.set(section, key, raw)

        settings.reload()
        self.tray.notify("Settings saved", "crab_settings.ini updated")

    def _reload_settings_ui(self, win):
        """Reload INI from disk and refresh the UI."""
        settings.reload()
        for lookup, (var, orig_type) in self._setting_vars.items():
            section, key = lookup.split(".", 1)
            value = settings.get(section, key, "")
            if orig_type is bool:
                var.set(value)
            else:
                var.set(str(value))

    def _open_ini_file(self, icon=None, item=None):
        """Open the INI file in the default text editor."""
        ini_path = settings.ini_path()
        try:
            subprocess.Popen(["notepad.exe", ini_path])
        except Exception:
            os.startfile(ini_path)

    # ─── Signature recording popup ───

    def _open_signature_recorder(self, icon=None, item=None):
        self._show_popup("signature")

    def _create_signature_popup(self):
        win = tk.Toplevel(self._tk_root)
        win.title("Crab \u2014 Record Voice Signatures")
        win.attributes("-topmost", True)
        win.configure(bg="#16213e")
        win.geometry("360x480")
        self._popup = win
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        win.geometry(f"360x480+{sw - 400}+{sh - 550}")

        tk.Label(win, text="\U0001F980  Voice Signature Training",
                 font=("Consolas", 11, "bold"), bg="#16213e", fg="white").pack(pady=(10, 2))
        tk.Label(win, text="Select a command, speak it clearly.\n"
                           "3\u20135 samples each for noisy-environment fallback.",
                 font=("Consolas", 8), bg="#16213e", fg="#a0a0a0",
                 wraplength=330, justify="left").pack(padx=10, pady=(0, 8))

        frame = tk.Frame(win, bg="#16213e")
        frame.pack(padx=10, fill="both", expand=True)
        sb = tk.Scrollbar(frame)
        sb.pack(side="right", fill="y")
        listbox = tk.Listbox(frame, font=("Consolas", 9), bg="#0f3460", fg="white",
                             selectbackground="#e94560", yscrollcommand=sb.set)
        listbox.pack(side="left", fill="both", expand=True)
        sb.config(command=listbox.yview)

        for cmd in COMMANDS:
            n = self.signature_bank.get_sample_count(cmd["phrase"])
            tag = f"  [{n}]" if n else ""
            listbox.insert("end", f"{cmd['phrase']}{tag}")

        status_var = tk.StringVar(value="Select a command, then click Record")
        tk.Label(win, textvariable=status_var, font=("Consolas", 8),
                 bg="#16213e", fg="#ffd700").pack(pady=4)

        def _record():
            sel = listbox.curselection()
            if not sel:
                status_var.set("Select a command first!")
                return
            phrase = COMMANDS[sel[0]]["phrase"]
            status_var.set(f'Say: "{phrase}"...')

            def _on_result(text, confidence, audio_data):
                ok = self.signature_bank.record_signature(phrase, audio_data)
                count = self.signature_bank.get_sample_count(phrase)

                def _update():
                    if ok:
                        status_var.set(f'Saved! "{phrase}" = {count} sample(s)  (heard: "{text}")')
                    else:
                        status_var.set("Too short \u2014 try again.")
                    for i, c in enumerate(COMMANDS):
                        nn = self.signature_bank.get_sample_count(c["phrase"])
                        tag2 = f"  [{nn}]" if nn else ""
                        listbox.delete(i)
                        listbox.insert(i, f"{c['phrase']}{tag2}")

                self._tk_root.after(0, _update)

            def _on_error(et, msg):
                self._tk_root.after(0, status_var.set, f"Error: {msg}")

            sig_listener = VoiceListener(
                on_result=_on_result, on_error=_on_error,
                on_status=lambda s: self._tk_root.after(0, status_var.set, {
                    "listening": "Listening...", "speak_now": f'Say: "{phrase}"',
                    "processing": "Processing...",
                }.get(s, "...")),
            )
            sig_listener.listen_once()

        tk.Button(win, text="\U0001f3a4  Record Sample", font=("Consolas", 10, "bold"),
                  bg="#e94560", fg="white", relief="flat", cursor="hand2",
                  command=_record).pack(pady=(2, 10))

    # ─── Commands list popup ───

    def _open_command_list(self, icon=None, item=None):
        self._show_popup("commands")

    def _create_command_popup(self):
        win = tk.Toplevel(self._tk_root)
        win.title("Crab \u2014 Voice Commands")
        win.attributes("-topmost", True)
        win.configure(bg="#16213e")
        self._popup = win
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        win.geometry(f"340x520+{sw - 380}+{sh - 590}")

        tk.Label(win, text="\U0001F980  Available Commands",
                 font=("Consolas", 11, "bold"), bg="#16213e", fg="white").pack(pady=(10, 5))

        txt = tk.Text(win, font=("Consolas", 9), bg="#0f3460", fg="white",
                      wrap="word", padx=10, pady=10)
        txt.pack(padx=10, pady=(0, 10), fill="both", expand=True)

        for cmd in COMMANDS:
            txt.insert("end", f"\u2022 {cmd['phrase']}\n", "phrase")
            aliases = cmd.get("aliases", [])
            if aliases:
                txt.insert("end", f"  also: {', '.join(aliases)}\n", "alias")
            txt.insert("end", "\n")

        txt.tag_config("phrase", foreground="#00ff88", font=("Consolas", 10, "bold"))
        txt.tag_config("alias", foreground="#a0a0a0")
        txt.config(state="disabled")

    # ─── Quit ───

    def _quit(self, icon=None, item=None):
        self.listener.cleanup()
        self.tray.stop()
        if self._tk_root:
            self._tk_root.after(0, self._tk_root.destroy)
        sys.exit(0)

    # ─── Run ───

    def run(self):
        print("Crab is in your system tray. Click the crab to listen.")
        print(f"Settings: {settings.ini_path()}")
        self.tray.run()


if __name__ == "__main__":
    _acquire_single_instance()
    app = CrabTray()
    app.run()
