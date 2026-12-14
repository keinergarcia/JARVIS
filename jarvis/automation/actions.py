from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import os
import shutil
import subprocess
import time
import unicodedata
import webbrowser
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from ..config import JarvisConfig
from ..events import Event, EventBus
from ..logging_setup import get_logger
from ..memory.store import MemoryStore
from ..perception.ocr import ocr_image
from ..perception.windows import (
    active_window,
    cursor_position,
    find_window,
    focus_window,
    get_monitors,
)
from ..util import truncate

log = get_logger("automation")


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class INPUT(ctypes.Structure):
    class _INPUT(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

    _anonymous_ = ("_input",)
    _fields_ = [("type", wintypes.DWORD), ("_input", _INPUT)]


KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_KEYUP = 0x0002
INPUT_KEYBOARD = 1
INPUT_MOUSE = 0
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800

VK = {
    "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B,
    "enter": 0x0D, "return": 0x0D, "escape": 0x1B, "esc": 0x1B, "tab": 0x09,
    "space": 0x20, "backspace": 0x08, "delete": 0x2E, "home": 0x24, "end": 0x23,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
    **{chr(code): code for code in range(ord("A"), ord("Z") + 1)},
    **{str(i): ord(str(i)) for i in range(10)},
}
for name, code in list(VK.items()):
    if len(name) == 1 and name.isalpha():
        VK[name.lower()] = code


def _send_inputs(inputs: list[INPUT]) -> None:
    if not inputs:
        return
    array = (INPUT * len(inputs))(*inputs)
    ctypes.windll.user32.SendInput(len(inputs), array, ctypes.sizeof(INPUT))


def send_unicode_text(text: str) -> None:
    inputs: list[INPUT] = []
    for char in text:
        if char == "\n":
            vk = VK["enter"]
            inputs.append(INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0, time=0, dwExtraInfo=None)))
            inputs.append(INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=None)))
            continue
        scan = ord(char)
        inputs.append(
            INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=0, wScan=scan, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=None))
        )
        inputs.append(
            INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=0, wScan=scan, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, time=0, dwExtraInfo=None))
        )
    _send_inputs(inputs)


def send_combo(combo: str) -> bool:
    keys = [part.strip().lower() for part in combo.split("+") if part.strip()]
    if not keys:
        return False
    vks = []
    for key in keys:
        if key not in VK:
            return False
        vks.append(VK[key])
    for vk in vks:
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        time.sleep(0.015)
    for vk in reversed(vks):
        ctypes.windll.user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
        time.sleep(0.015)
    return True


def click_at(x: int, y: int, button: str = "left") -> None:
    ctypes.windll.user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    down = MOUSEEVENTF_RIGHTDOWN if button == "right" else MOUSEEVENTF_LEFTDOWN
    up = MOUSEEVENTF_RIGHTUP if button == "right" else MOUSEEVENTF_LEFTUP
    ctypes.windll.user32.mouse_event(down, 0, 0, 0, 0)
    ctypes.windll.user32.mouse_event(up, 0, 0, 0, 0)


APP_ALIASES = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "google crome": "chrome",
    "crome": "chrome",
    "g chrome": "chrome",
    "google": "chrome",
    "navegador": "chrome",
    "edge": "edge",
    "microsoft edge": "edge",
    "firefox": "firefox",
    "mozilla firefox": "firefox",
    "notepad": "notepad",
    "bloc de notas": "notepad",
    "calculadora": "calc",
    "calculator": "calc",
    "calc": "calc",
    "explorador": "explorer",
    "explorador de archivos": "explorer",
    "explorer": "explorer",
    "paint": "paint",
    "mspaint": "paint",
    "vscode": "code",
    "vs code": "code",
    "visual studio code": "code",
}
BROWSER_APPS = {"chrome", "edge", "firefox"}
INCOGNITO_FLAGS = {
    "chrome": "--incognito",
    "edge": "--inprivate",
    "firefox": "-private-window",
}


def normalize_app_name(value: str) -> str:
    key = " ".join(str(value or "").strip().casefold().split())
    return APP_ALIASES.get(key, "")


def _env_dir(name: str) -> Path | None:
    value = os.environ.get(name)
    return Path(value) if value else None


def _which(*names: str) -> str:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return ""


def _app_candidates(app: str) -> list[str]:
    system_root = _env_dir("SystemRoot") or Path(r"C:\Windows")
    local = _env_dir("LOCALAPPDATA")
    program_files = _env_dir("ProgramFiles")
    program_files_x86 = _env_dir("ProgramFiles(x86)")
    candidates: list[str] = []
    if app == "chrome":
        candidates.extend(filter(None, [_which("chrome.exe", "chrome")]))
        for root in (program_files, program_files_x86, local):
            if root:
                candidates.append(str(root / "Google" / "Chrome" / "Application" / "chrome.exe"))
    elif app == "edge":
        candidates.extend(filter(None, [_which("msedge.exe", "msedge")]))
        for root in (program_files_x86, program_files):
            if root:
                candidates.append(str(root / "Microsoft" / "Edge" / "Application" / "msedge.exe"))
    elif app == "firefox":
        candidates.extend(filter(None, [_which("firefox.exe", "firefox")]))
        for root in (program_files, program_files_x86):
            if root:
                candidates.append(str(root / "Mozilla Firefox" / "firefox.exe"))
    elif app == "notepad":
        candidates.extend(filter(None, [_which("notepad.exe", "notepad")]))
        candidates.append(str(system_root / "System32" / "notepad.exe"))
    elif app == "calc":
        candidates.extend(filter(None, [_which("calc.exe", "calc")]))
        candidates.append(str(system_root / "System32" / "calc.exe"))
    elif app == "explorer":
        candidates.extend(filter(None, [_which("explorer.exe", "explorer")]))
        candidates.append(str(system_root / "explorer.exe"))
    elif app == "paint":
        candidates.extend(filter(None, [_which("mspaint.exe", "mspaint")]))
        candidates.append(str(system_root / "System32" / "mspaint.exe"))
    elif app == "code":
        candidates.extend(filter(None, [_which("code.exe")]))
        if local:
            candidates.append(str(local / "Programs" / "Microsoft VS Code" / "Code.exe"))
        if program_files:
            candidates.append(str(program_files / "Microsoft VS Code" / "Code.exe"))
    unique: list[str] = []
    seen: set[str] = set()
    for item in candidates:
        if not item or item in seen:
            continue
        seen.add(item)
        unique.append(item)
    return unique


def find_app_executable(app: str) -> str:
    app = normalize_app_name(app)
    if not app:
        return ""
    for candidate in _app_candidates(app):
        try:
            if Path(candidate).is_file():
                return str(Path(candidate))
        except OSError:
            continue
    return ""


def build_app_command(app: str, *, incognito: bool = False, url: str = "") -> list[str]:
    app = normalize_app_name(app)
    if not app:
        return []
    executable = find_app_executable(app)
    if not executable:
        return []
    if app in BROWSER_APPS:
        command = [executable]
        if incognito:
            flag = INCOGNITO_FLAGS.get(app)
            if not flag:
                return []
            command.append(flag)
        if url:
            command.append(url)
        return command
    if incognito or url:
        return []
    return [executable]


def is_http_url(value: str) -> bool:
    try:
        parsed = urlparse(str(value or "").strip())
    except Exception:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _match_text(value: str) -> str:
    text = unicodedata.normalize("NFD", value or "")
    text = "".join(char for char in text if unicodedata.category(char) != "Mn")
    return " ".join(text.casefold().split())


class DesktopAutomation:
    def __init__(
        self,
        config: JarvisConfig,
        store: MemoryStore,
        bus: EventBus,
        screen_provider: Callable[..., Any] | None = None,
    ) -> None:
        self.config = config
        self.store = store
        self.bus = bus
        self.screen_provider = screen_provider
        self._last_pending_id: str | None = None

    def _validate(self, action: str, params: dict[str, Any]) -> str:
        if not self.config.privacy.allow_desktop_actions:
            return "Las acciones de escritorio están desactivadas en privacidad."
        if action not in self.config.automation.allowed_actions:
            return f"Acción no permitida: {action}"
        if action == "type_text":
            text = str(params.get("text", ""))
            if not text:
                return "Falta el texto"
            # Sin límite de caracteres: el contenido lo controla el usuario.
        if action == "send_keys":
            combo = str(params.get("keys", "")).strip()
            if not combo:
                return "Faltan las teclas"
            # Sin lista blanca de combinaciones: send_combo valida que las
            # teclas existan.
        if action == "focus_window":
            if not params.get("title") and not params.get("process"):
                return "Falta título o proceso de la ventana"
        if action == "click":
            try:
                int(params["x"]), int(params["y"])
            except Exception:
                return "Coordenadas inválidas"
        if action == "scroll":
            try:
                int(params.get("delta", 0))
            except Exception:
                return "Delta inválido"
        if action == "open_app":
            app = normalize_app_name(str(params.get("app", "")))
            if not app:
                return "Aplicación no permitida o desconocida"
            if params.get("incognito") and app not in BROWSER_APPS:
                return "El modo incógnito solo está disponible para navegadores"
            url = str(params.get("url", "")).strip()
            if url and not is_http_url(url):
                return "URL no válida (solo http/https)"
            if url and app not in BROWSER_APPS:
                return "Solo los navegadores pueden abrir una URL"
            if not find_app_executable(app):
                return f"No encuentro la aplicación: {app}"
        if action == "open_url":
            url = str(params.get("url", "")).strip()
            if not is_http_url(url):
                return "URL no válida (solo http/https)"
            browser = normalize_app_name(str(params.get("browser", ""))) or "default"
            if browser != "default" and browser not in BROWSER_APPS:
                return f"Navegador no permitido: {browser}"
            if params.get("incognito") and browser == "default":
                return "El modo incógnito requiere un navegador compatible"
        if action == "click_text":
            if not str(params.get("text", "")).strip():
                return "Falta el texto sobre el que hacer clic"
        return ""

    def request(
        self,
        action: str,
        params: dict[str, Any],
        *,
        requested_by: str = "mcp",
        wait: bool = True,
    ) -> dict[str, Any]:
        error = self._validate(action, params)
        if error:
            return {"ok": False, "error": error, "status": "rejected"}
        action_row = self.store.create_action(
            action,
            params,
            requested_by,
            self.config.privacy.action_timeout_seconds,
        )
        if not self.config.privacy.require_action_approval:
            # El usuario ha desactivado la aprobación por acción: se ejecuta
            # de inmediato, pero queda el registro en la tabla de acciones.
            self.store.decide_action(action_row["id"], "approved")
            self.bus.publish(
                Event(
                    type="action.auto_approved",
                    summary=f"Acción ejecutada automáticamente: {action}",
                    data=action_row,
                )
            )
            result = self.execute(action_row["id"])
            result["auto_executed"] = True
            result["status"] = "executed" if result.get("ok") else "error"
            return result
        if not wait:
            previous = self._last_pending_id
            if previous and previous != action_row["id"]:
                previous_row = self.store.get_action(previous)
                if previous_row and previous_row["status"] == "pending":
                    self.store.decide_action(previous, "cancelled")
            self._last_pending_id = action_row["id"]
        self.bus.publish(
            Event(
                type="action.pending",
                summary=f"Acción pendiente de aprobación: {action}",
                data=action_row,
            )
        )
        if not wait:
            return {"ok": True, **action_row}
        deadline = time.time() + self.config.privacy.action_timeout_seconds + 3
        while time.time() < deadline:
            current = self.store.get_action(action_row["id"])
            if current is None:
                return {"ok": False, "error": "Acción perdida", "status": "error"}
            status = current["status"]
            if status == "approved":
                return self.execute(action_row["id"])
            if status in {"denied", "expired", "cancelled"}:
                return {
                    "ok": False,
                    "error": f"Acción {status}",
                    "status": status,
                    "action": current,
                }
            time.sleep(0.4)
        self.store.decide_action(action_row["id"], "expired")
        return {"ok": False, "error": "Tiempo de aprobación agotado", "status": "expired"}

    def decide(self, action_id: str, approve: bool) -> dict[str, Any]:
        current = self.store.get_action(action_id)
        if current is None:
            return {"ok": False, "error": "Acción no encontrada"}
        if current["status"] != "pending":
            return {"ok": False, "error": f"Estado actual: {current['status']}", "action": current}
        updated = self.store.decide_action(action_id, "approved" if approve else "denied")
        if self._last_pending_id == action_id:
            self._last_pending_id = None
        self.bus.publish(
            Event(
                type="action.approved" if approve else "action.denied",
                summary=f"Acción {'aprobada' if approve else 'denegada'}: {current['action']}",
                data=current,
            )
        )
        return {"ok": True, "action": updated}

    def has_pending(self) -> bool:
        action_id = self._last_pending_id
        if not action_id:
            return False
        current = self.store.get_action(action_id)
        return bool(
            current
            and current["status"] == "pending"
            and float(current.get("expires_ts", 0)) > time.time()
        )

    def approve_last(self) -> dict[str, Any]:
        action_id = self._last_pending_id
        if not action_id:
            return {"ok": False, "error": "No hay ninguna acción pendiente"}
        current = self.store.get_action(action_id)
        if current is None or current["status"] != "pending":
            self._last_pending_id = None
            status = current["status"] if current else "inexistente"
            return {"ok": False, "error": f"La acción ya no está pendiente ({status})"}
        decided = self.decide(action_id, True)
        if not decided.get("ok"):
            self._last_pending_id = None
            return decided
        return self.execute(action_id)

    def deny_last(self) -> dict[str, Any]:
        action_id = self._last_pending_id
        if not action_id:
            return {"ok": False, "error": "No hay ninguna acción pendiente"}
        current = self.store.get_action(action_id)
        if current is None or current["status"] != "pending":
            self._last_pending_id = None
            status = current["status"] if current else "inexistente"
            return {"ok": False, "error": f"La acción ya no está pendiente ({status})"}
        return self.decide(action_id, False)

    def _locate_text(self, target: str) -> dict[str, Any]:
        """Localiza un texto visible por OCR y devuelve su centro en pantalla."""
        if self.screen_provider is None:
            return {"ok": False, "error": "No hay captura disponible para localizar el texto"}
        window = active_window()
        monitor_index = window.monitor_index if window else None
        if monitor_index is None:
            cursor = cursor_position()
            monitor_index = cursor.get("monitor_index") if cursor else None
        try:
            pair = self.screen_provider(monitor_index)
        except Exception as exc:
            return {"ok": False, "error": f"No se pudo capturar la pantalla: {exc}"}
        if not pair:
            return {"ok": False, "error": "No hay ningún fotograma disponible"}
        frame, image = pair
        frame_monitor = getattr(frame, "monitor_index", monitor_index)
        monitor = next(
            (item for item in get_monitors() if item.index == frame_monitor), None
        )
        if monitor is None:
            monitors = get_monitors()
            monitor = monitors[0] if monitors else None
        if monitor is None:
            return {"ok": False, "error": "No hay monitores disponibles"}
        result = ocr_image(
            image,
            preferred_languages=["es-ES", "es-MX", "en-US"],
            max_width=self.config.vision.ocr_max_width,
        )
        wanted = _match_text(target)
        if not wanted:
            return {"ok": False, "error": "Texto vacío"}
        exact = []
        partial = []
        for line in result.lines:
            text = _match_text(line.text)
            if not text:
                continue
            if text == wanted:
                exact.append(line)
            elif wanted in text or text in wanted:
                partial.append(line)
        chosen = (exact or partial or [None])[0]
        if chosen is None:
            return {
                "ok": False,
                "error": f"No encontré «{target}» en la pantalla",
                "ocr_chars": len(result.text),
            }
        scale_x = monitor.width / max(1, int(image.shape[1]))
        scale_y = monitor.height / max(1, int(image.shape[0]))
        x = monitor.x + int((chosen.x + chosen.width / 2) * scale_x)
        y = monitor.y + int((chosen.y + chosen.height / 2) * scale_y)
        return {
            "ok": True,
            "text": chosen.text,
            "x": x,
            "y": y,
            "monitor_index": monitor.index,
            "ocr_chars": len(result.text),
        }

    def execute(self, action_id: str) -> dict[str, Any]:
        current = self.store.get_action(action_id)
        if current is None:
            return {"ok": False, "error": "Acción no encontrada"}
        if current["status"] != "approved":
            return {"ok": False, "error": f"La acción no está aprobada ({current['status']})"}
        action = current["action"]
        params = current["params"]
        started = time.time()
        try:
            result: dict[str, Any] = {"ok": True}
            if action == "focus_window":
                window = find_window(
                    title=params.get("title"),
                    process=params.get("process"),
                    exact=bool(params.get("exact", False)),
                )
                if window is None:
                    result = {"ok": False, "error": "Ventana no encontrada"}
                else:
                    focused = focus_window(window.hwnd)
                    result = {
                        "ok": focused,
                        "window": window.to_dict(),
                        "error": "" if focused else "Windows rechazó el cambio de foco",
                    }
            elif action == "type_text":
                send_unicode_text(str(params.get("text", "")))
                result = {"ok": True, "chars": len(str(params.get("text", "")))}
            elif action == "send_keys":
                combo = str(params.get("keys", ""))
                result = {"ok": send_combo(combo), "keys": combo}
                if not result["ok"]:
                    result["error"] = "Combinación no reconocida"
            elif action == "click":
                x, y, button = int(params["x"]), int(params["y"]), str(params.get("button", "left"))
                if not any(
                    monitor.x <= x < monitor.x + monitor.width
                    and monitor.y <= y < monitor.y + monitor.height
                    for monitor in get_monitors()
                ):
                    result = {"ok": False, "error": "Coordenadas fuera de los monitores"}
                else:
                    click_at(x, y, button)
                    result = {"ok": True, "x": x, "y": y}
            elif action == "scroll":
                ctypes.windll.user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, int(params.get("delta", 0)), 0)
                result = {"ok": True}
            elif action == "open_app":
                app = normalize_app_name(str(params.get("app", "")))
                url = str(params.get("url", "")).strip()
                incognito = bool(params.get("incognito", False))
                command = build_app_command(app, incognito=incognito, url=url)
                if not command:
                    result = {"ok": False, "error": f"No se pudo preparar la aplicación: {app}"}
                else:
                    process = subprocess.Popen(
                        command,
                        close_fds=True,
                        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                    )
                    result = {
                        "ok": True,
                        "app": app,
                        "pid": process.pid,
                        "command": command,
                    }
            elif action == "open_url":
                url = str(params.get("url", "")).strip()
                browser = normalize_app_name(str(params.get("browser", ""))) or "default"
                incognito = bool(params.get("incognito", False))
                if browser == "default":
                    opened = webbrowser.open(url, new=2)
                    result = (
                        {"ok": True, "url": url, "browser": "default"}
                        if opened
                        else {
                            "ok": False,
                            "error": "No se pudo abrir el navegador predeterminado",
                            "url": url,
                            "browser": "default",
                        }
                    )
                else:
                    command = build_app_command(browser, incognito=incognito, url=url)
                    if not command:
                        result = {"ok": False, "error": f"No se pudo abrir el navegador: {browser}"}
                    else:
                        process = subprocess.Popen(
                            command,
                            close_fds=True,
                            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                        )
                        result = {
                            "ok": True,
                            "url": url,
                            "browser": browser,
                            "pid": process.pid,
                            "command": command,
                        }
            elif action == "click_text":
                target = str(params.get("text", "")).strip()
                located = self._locate_text(target)
                if not located.get("ok"):
                    result = located
                else:
                    button = str(params.get("button", "left"))
                    click_at(int(located["x"]), int(located["y"]), button)
                    result = {
                        "ok": True,
                        "text": located["text"],
                        "x": located["x"],
                        "y": located["y"],
                        "button": button,
                    }
            else:
                result = {"ok": False, "error": f"Acción desconocida: {action}"}
            result["latency_ms"] = int((time.time() - started) * 1000)
            self.store.set_action_result(action_id, "executed" if result.get("ok") else "error", result)
            self.bus.publish(
                Event(
                    type="action.executed" if result.get("ok") else "action.error",
                    summary=f"Acción {'ejecutada' if result.get('ok') else 'falló'}: {action}",
                    severity="info" if result.get("ok") else "warning",
                    data=result,
                )
            )
            return {"ok": bool(result.get("ok")), "action_id": action_id, "result": result, "error": result.get("error", "")}
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            result = {"ok": False, "error": message}
            self.store.set_action_result(action_id, "error", result)
            self.bus.publish(
                Event(type="action.error", summary=f"Acción falló: {truncate(message, 200)}", severity="warning")
            )
            return {"ok": False, "action_id": action_id, "error": message}

    def pending(self) -> list[dict[str, Any]]:
        return self.store.pending_actions()

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.config.privacy.allow_desktop_actions,
            "requires_approval": self.config.privacy.require_action_approval,
            "allowed_actions": self.config.automation.allowed_actions,
            "last_pending_id": self._last_pending_id,
            "pending": self.store.pending_actions(),
        }
