from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import psutil

from ..config import DATA_DIR


class MetricsCollector:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_gpu: tuple[float, dict[str, Any]] = (0.0, {})
        self._last_collect: tuple[float, dict[str, Any]] | None = None
        self._last_cpu: float = 0.0
        self._process = psutil.Process(os.getpid())
        self._nvidia_smi = shutil.which("nvidia-smi") or "nvidia-smi"

    def gpu(self) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            if now - self._last_gpu[0] < 1.5 and self._last_gpu[1]:
                return self._last_gpu[1]
        value: dict[str, Any] = {"available": False}
        try:
            completed = subprocess.run(
                [
                    self._nvidia_smi,
                    "--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=2.0,
                encoding="utf-8",
                errors="replace",
            )
            if completed.returncode == 0 and completed.stdout.strip():
                first = completed.stdout.strip().splitlines()[0]
                parts = [part.strip() for part in first.split(",")]
                if len(parts) >= 5:
                    used = float(parts[1])
                    total = float(parts[2])
                    value = {
                        "available": True,
                        "name": parts[0],
                        "memory_used_mb": used,
                        "memory_total_mb": total,
                        "memory_percent": round(used / total * 100, 1) if total else 0.0,
                        "utilization_percent": float(parts[3]),
                        "temperature_c": float(parts[4]),
                    }
        except Exception as exc:
            value = {"available": False, "error": str(exc)[:200]}
        with self._lock:
            self._last_gpu = (now, value)
        return value

    def system(self) -> dict[str, Any]:
        cpu = psutil.cpu_percent(interval=None)
        memory = psutil.virtual_memory()
        try:
            process_memory = self._process.memory_info().rss
        except Exception:
            process_memory = 0
        data_bytes = 0
        try:
            for root, _dirs, files in os.walk(DATA_DIR):
                for name in files:
                    try:
                        data_bytes += (Path(root) / name).stat().st_size
                    except OSError:
                        pass
        except Exception:
            pass
        return {
            "cpu_percent": cpu,
            "ram_used_mb": round((memory.total - memory.available) / (1024 * 1024), 1),
            "ram_total_mb": round(memory.total / (1024 * 1024), 1),
            "ram_percent": memory.percent,
            "process_ram_mb": round(process_memory / (1024 * 1024), 1),
            "data_bytes": data_bytes,
            "uptime_seconds": round(time.time() - psutil.boot_time(), 1),
        }

    def collect(self) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            if self._last_collect and now - self._last_collect[0] < 2.0:
                return self._last_collect[1]
        value = {"system": self.system(), "gpu": self.gpu(), "ts": now}
        with self._lock:
            self._last_collect = (now, value)
        return value
