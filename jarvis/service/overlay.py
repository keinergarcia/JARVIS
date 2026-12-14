from __future__ import annotations

import os
import queue
import subprocess
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, TYPE_CHECKING

from ..logging_setup import get_logger

if TYPE_CHECKING:
    from .runtime import JarvisRuntime

log = get_logger("overlay")

EDGE_PATHS = [
    Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
    Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Microsoft/Edge/Application/msedge.exe",
]


class StatusOverlay:
    """Always-on-top status capsule for background operation.

    It is deliberately tiny: no dashboard, no browser, no console. It shows
    whether the microphone and capture are active, lets the user mute/pause or
    stop JARVIS, and opens the dashboard on double-click.
    """

    def __init__(self, runtime: "JarvisRuntime", url: str) -> None:
        self.runtime = runtime
        self.url = url
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._root: Any = None
        self._error = ""
        self._mic_dot: Any = None
        self._cap_dot: Any = None
        self._state_text: Any = None
        self._mic_text: Any = None
        self._cap_text: Any = None
        self._last_status: dict[str, Any] = {}
        self._drag_x = 0
        self._drag_y = 0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="jarvis-overlay", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
        self._thread = None

    @property
    def available(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._error

    def _status(self) -> dict[str, Any]:
        return {"voice": self.runtime.voice_status(), "obs": self.runtime.observation_status()}

    def _run(self) -> None:
        try:
            import tkinter as tk
            from tkinter import font as tkfont

            root = tk.Tk()
            self._root = root
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            root.attributes("-alpha", 0.93)
            try:
                root.attributes("-toolwindow", True)
            except Exception:
                pass
            width, height = 285, 56
            x = max(8, root.winfo_screenwidth() - width - 18)
            y = 16
            root.geometry(f"{width}x{height}+{x}+{y}")
            root.configure(bg="#071019")

            frame = tk.Frame(root, bg="#071019", highlightthickness=1, highlightbackground="#1b3d50")
            frame.pack(fill="both", expand=True)
            brand = tk.Label(
                frame,
                text="J",
                bg="#58e6ff",
                fg="#03131a",
                font=tkfont.Font(family="Segoe UI", size=13, weight="bold"),
                width=2,
            )
            brand.pack(side="left", padx=(8, 7), pady=9)
            text_frame = tk.Frame(frame, bg="#071019")
            text_frame.pack(side="left", fill="both", expand=True)
            title = tk.Label(
                text_frame,
                text="JARVIS",
                bg="#071019",
                fg="#eaf6ff",
                font=tkfont.Font(family="Segoe UI", size=10, weight="bold"),
                anchor="w",
            )
            title.pack(anchor="w", pady=(7, 0))
            self._state_text = tk.Label(
                text_frame,
                text="Iniciando…",
                bg="#071019",
                fg="#85a8bd",
                font=tkfont.Font(family="Segoe UI", size=8),
                anchor="w",
            )
            self._state_text.pack(anchor="w", pady=(0, 6))

            dots = tk.Frame(frame, bg="#071019")
            dots.pack(side="right", padx=(2, 9), pady=9)
            mic_row = tk.Frame(dots, bg="#071019")
            mic_row.pack(anchor="e")
            self._mic_dot = tk.Canvas(mic_row, width=10, height=10, bg="#071019", highlightthickness=0)
            self._mic_dot.pack(side="left")
            self._mic_dot.create_oval(2, 2, 9, 9, fill="#405665", tags="dot")
            self._mic_text = tk.Label(
                mic_row, text="MIC", bg="#071019", fg="#85a8bd",
                font=tkfont.Font(family="Consolas", size=7),
            )
            self._mic_text.pack(side="left", padx=(4, 0))
            cap_row = tk.Frame(dots, bg="#071019")
            cap_row.pack(anchor="e", pady=(3, 0))
            self._cap_dot = tk.Canvas(cap_row, width=10, height=10, bg="#071019", highlightthickness=0)
            self._cap_dot.pack(side="left")
            self._cap_dot.create_oval(2, 2, 9, 9, fill="#405665", tags="dot")
            self._cap_text = tk.Label(
                cap_row, text="CAP", bg="#071019", fg="#85a8bd",
                font=tkfont.Font(family="Consolas", size=7),
            )
            self._cap_text.pack(side="left", padx=(4, 0))

            menu = tk.Menu(root, tearoff=0, bg="#0b1b2a", fg="#eaf6ff", activebackground="#123a4d")

            def open_dashboard() -> None:
                edge = next((path for path in EDGE_PATHS if path.exists()), None)
                if edge:
                    subprocess.Popen([str(edge), f"--app={self.url}", "--window-size=1400,950"])
                else:
                    webbrowser.open(self.url)

            def toggle_mic() -> None:
                def run() -> None:
                    if self.runtime.voice is None:
                        return
                    muted = self.runtime.voice_status().get("muted", False)
                    self.runtime.voice.mute(not muted)
                threading.Thread(target=run, daemon=True).start()

            def toggle_capture() -> None:
                def run() -> None:
                    if self.runtime.observation_status().get("active"):
                        self.runtime.stop_observation()
                    else:
                        self.runtime.start_observation()
                threading.Thread(target=run, daemon=True).start()

            def stop_all() -> None:
                def run() -> None:
                    try:
                        self.runtime.shutdown()
                    finally:
                        os._exit(0)
                threading.Thread(target=run, daemon=True).start()

            menu.add_command(label="Abrir dashboard", command=open_dashboard)
            menu.add_separator()
            menu.add_command(label="Silenciar / activar micrófono", command=toggle_mic)
            menu.add_command(label="Pausar / reanudar captura", command=toggle_capture)
            menu.add_separator()
            menu.add_command(label="Detener JARVIS", command=stop_all)

            def on_right_click(event: Any) -> None:
                menu.tk_popup(event.x_root, event.y_root)

            def on_press(event: Any) -> None:
                self._drag_x = event.x_root
                self._drag_y = event.y_root

            def on_drag(event: Any) -> None:
                dx = event.x_root - self._drag_x
                dy = event.y_root - self._drag_y
                self._drag_x = event.x_root
                self._drag_y = event.y_root
                root.geometry(f"+{root.winfo_x() + dx}+{root.winfo_y() + dy}")

            for widget in (frame, text_frame, title, self._state_text, brand):
                widget.bind("<Button-1>", on_press)
                widget.bind("<B1-Motion>", on_drag)
                widget.bind("<Double-Button-1>", lambda _event: open_dashboard())
                widget.bind("<Button-3>", on_right_click)
            for widget in (mic_row, cap_row, self._mic_dot, self._cap_dot, self._mic_text, self._cap_text):
                widget.bind("<Button-1>", toggle_mic)
                widget.bind("<Button-3>", on_right_click)

            self._ready.set()
            self._tick()
            root.mainloop()
        except Exception as exc:
            self._error = f"{type(exc).__name__}: {exc}"
            log.warning("overlay no disponible: %s", self._error)
            self._ready.set()
        finally:
            self._root = None

    def _tick(self) -> None:
        if self._stop.is_set():
            try:
                self._root.destroy()
            except Exception:
                pass
            return
        try:
            status = self._status()
            self._apply(status)
        except Exception as exc:
            log.debug("overlay status: %s", exc)
        try:
            self._root.after(1000, self._tick)
        except Exception:
            pass

    def _apply(self, status: dict[str, Any]) -> None:
        if not self._root:
            return
        voice = status.get("voice") or {}
        obs = status.get("obs") or {}
        mic_on = bool(
            voice.get("enabled")
            and voice.get("microphone", {}).get("running")
            and not voice.get("muted")
        )
        capture_on = bool(obs.get("active"))
        state = str(voice.get("state", "—"))
        labels = {
            "idle": "EN ESPERA · di JARVIS",
            "listening": "ESCUCHANDO",
            "thinking": "PENSANDO",
            "speaking": "HABLANDO",
            "follow_up": "CONVERSACIÓN ABIERTA",
            "muted": "MICRÓFONO SILENCIADO",
            "loading": "CARGANDO MODELOS",
            "unavailable": "VOZ NO DISPONIBLE",
            "disabled": "VOZ DESACTIVADA",
            "stopped": "DETENIDO",
        }
        text = labels.get(state, state.upper())
        self._state_text.configure(text=text, fg="#85a8bd")
        mic_color = "#4dffb8" if mic_on else "#ff5e7d"
        cap_color = "#58e6ff" if capture_on else "#405665"
        self._mic_dot.itemconfigure("dot", fill=mic_color)
        self._cap_dot.itemconfigure("dot", fill=cap_color)
        self._mic_text.configure(fg=mic_color)
        self._cap_text.configure(fg=cap_color)
