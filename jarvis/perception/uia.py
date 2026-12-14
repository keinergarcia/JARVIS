from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from ..models import WindowInfo
from ..util import truncate
from .windows import active_window


@dataclass(slots=True)
class UIAElement:
    control_type: str
    name: str
    automation_id: str = ""
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0
    enabled: bool = True
    offscreen: bool = False
    value: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "control_type": self.control_type,
            "name": self.name,
            "automation_id": self.automation_id,
            "rect": {"x": self.x, "y": self.y, "width": self.width, "height": self.height},
            "enabled": self.enabled,
            "offscreen": self.offscreen,
            "value": self.value,
        }


@dataclass(slots=True)
class UIASnapshot:
    window: dict[str, Any] | None = None
    elements: list[UIAElement] = field(default_factory=list)
    text: str = ""
    duration_ms: float = 0.0
    error: str = ""

    def to_dict(self, include_elements: bool = True, max_elements: int = 80) -> dict[str, Any]:
        out: dict[str, Any] = {
            "window": self.window,
            "text": self.text,
            "duration_ms": round(self.duration_ms, 1),
            "error": self.error,
            "element_count": len(self.elements),
        }
        if include_elements:
            out["elements"] = [element.to_dict() for element in self.elements[:max_elements]]
        return out


def _bounds(control: Any) -> tuple[int, int, int, int]:
    try:
        rect = control.BoundingRectangle
        return (
            int(rect.left),
            int(rect.top),
            max(0, int(rect.width())),
            max(0, int(rect.height())),
        )
    except Exception:
        return (0, 0, 0, 0)


def _value(control: Any) -> str:
    try:
        pattern = control.GetValuePattern()
        if pattern:
            return truncate(str(pattern.Value or ""), 500)
    except Exception:
        pass
    try:
        pattern = control.GetTextPattern()
        if pattern:
            text = pattern.DocumentRange.GetText(800)
            return truncate(str(text or ""), 500)
    except Exception:
        pass
    return ""


def snapshot_control(
    control: Any,
    *,
    max_depth: int = 4,
    max_nodes: int = 180,
    max_children: int = 40,
) -> tuple[list[UIAElement], str]:
    elements: list[UIAElement] = []
    texts: list[str] = []

    def walk(node: Any, depth: int) -> None:
        if len(elements) >= max_nodes:
            return
        try:
            control_type = str(node.ControlTypeName or "")
            name = str(node.Name or "")
            automation_id = str(node.AutomationId or "")
            enabled = bool(node.IsEnabled)
            offscreen = bool(node.IsOffscreen)
        except Exception:
            return
        x, y, width, height = _bounds(node)
        value = _value(node) if control_type in {"EditControl", "DocumentControl", "ComboBoxControl"} else ""
        if name or value or control_type not in {"PaneControl", "GroupControl", "CustomControl"}:
            element = UIAElement(
                control_type=control_type,
                name=truncate(name, 300),
                automation_id=truncate(automation_id, 120),
                x=x,
                y=y,
                width=width,
                height=height,
                enabled=enabled,
                offscreen=offscreen,
                value=value,
            )
            elements.append(element)
            label = name or value
            if label:
                texts.append(f"{control_type}: {label}")
        if depth >= max_depth:
            return
        try:
            children = list(node.GetChildren())
        except Exception:
            return
        for child in children[:max_children]:
            walk(child, depth + 1)

    walk(control, 0)
    deduped: list[str] = []
    seen: set[str] = set()
    for text in texts:
        if text not in seen:
            seen.add(text)
            deduped.append(text)
    return elements, truncate("\n".join(deduped), 12000)


def _element_from_control(control: Any) -> UIAElement:
    x, y, width, height = _bounds(control)
    return UIAElement(
        control_type=str(control.ControlTypeName or ""),
        name=truncate(str(control.Name or ""), 300),
        automation_id=truncate(str(control.AutomationId or ""), 120),
        x=x,
        y=y,
        width=width,
        height=height,
        enabled=bool(control.IsEnabled),
        offscreen=bool(control.IsOffscreen),
        value=_value(control),
    )


def uia_element_at(x: int, y: int) -> dict[str, Any] | None:
    """Elemento de accesibilidad bajo el cursor, útil para «¿qué señalo?»."""
    import uiautomation as auto

    try:
        auto.SetGlobalSearchTimeout(0.7)
    except Exception:
        pass
    try:
        control = auto.ControlFromPoint(int(x), int(y))
    except Exception:
        return None
    if control is None:
        return None
    for _ in range(8):
        try:
            element = _element_from_control(control)
        except Exception:
            return None
        if element.name or element.value or element.control_type not in {
            "PaneControl",
            "GroupControl",
            "CustomControl",
        }:
            return element.to_dict()
        try:
            parent = control.GetParentControl()
        except Exception:
            parent = None
        if parent is None:
            return element.to_dict()
        control = parent
    try:
        return _element_from_control(control).to_dict()
    except Exception:
        return None


def uia_snapshot(
    hwnd: int | None = None,
    *,
    max_depth: int = 4,
    max_nodes: int = 180,
) -> UIASnapshot:
    import uiautomation as auto

    started = time.perf_counter()
    try:
        window = active_window()
        if window is None:
            return UIASnapshot(error="No active window", duration_ms=(time.perf_counter() - started) * 1000)
        target_hwnd = hwnd or window.hwnd
        try:
            auto.SetGlobalSearchTimeout(0.7)
        except Exception:
            pass
        control = auto.ControlFromHandle(target_hwnd)
        window_dict = window.to_dict()
        if control is None:
            return UIASnapshot(
                window=window_dict,
                error="UIA no pudo obtener el control de la ventana",
                duration_ms=(time.perf_counter() - started) * 1000,
            )
        elements, text = snapshot_control(control, max_depth=max_depth, max_nodes=max_nodes)
        return UIASnapshot(
            window=window_dict,
            elements=elements,
            text=text,
            duration_ms=(time.perf_counter() - started) * 1000,
        )
    except Exception as exc:
        return UIASnapshot(
            error=f"{type(exc).__name__}: {exc}",
            duration_ms=(time.perf_counter() - started) * 1000,
        )
