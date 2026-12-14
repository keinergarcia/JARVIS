from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Any

from .config import MODEL_DIR, ROOT, JarvisConfig, ensure_token, load_config
from .logging_setup import setup_logging

EDGE_PATHS = [
    Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
    Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Microsoft/Edge/Application/msedge.exe",
]

VOSK_MODEL_URL = "https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip"
VOSK_MODEL_SHA256 = "09b239888f633ef2f0b4e09736e3d9936acfd810bc65d53fad45261762c6511f"
WHISPER_REPOS = {
    "tiny": "Systran/faster-whisper-tiny",
    "base": "Systran/faster-whisper-base",
    "small": "Systran/faster-whisper-small",
    "medium": "Systran/faster-whisper-medium",
}
WHISPER_FILES = ("config.json", "tokenizer.json", "vocabulary.txt")
WHISPER_MIN_BYTES = {
    "tiny": 60 * 1024 * 1024,
    "base": 100 * 1024 * 1024,
    "small": 400 * 1024 * 1024,
    "medium": 900 * 1024 * 1024,
}


def _ensure_vad_model() -> str:
    target = MODEL_DIR / "vad" / "silero_vad.onnx"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        return str(target)
    source = MODEL_DIR / "openwakeword" / "silero_vad.onnx"
    if source.exists():
        shutil.copy2(source, target)
        return str(target)
    raise FileNotFoundError(
        "No se encontró silero_vad.onnx; ejecuta setup-models de nuevo para descargar openWakeWord"
    )


def _ensure_whisper_local(size: str) -> str:
    """Download a faster-whisper model into models/whisper-<size>.

    Direct HTTPS downloads are used instead of letting faster-whisper resolve
    the Hugging Face cache at first voice command: the voice loop must never
    block on a network or xet download.
    """
    repo = WHISPER_REPOS.get(size)
    if not repo:
        raise ValueError(f"Modelo Whisper no soportado: {size}")
    target = MODEL_DIR / f"whisper-{size}"
    target.mkdir(parents=True, exist_ok=True)
    base = f"https://huggingface.co/{repo}/resolve/main"
    import httpx

    with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(900.0, connect=15.0)) as client:
        for name in WHISPER_FILES:
            path = target / name
            if path.exists() and path.stat().st_size > 0:
                continue
            with client.stream("GET", f"{base}/{name}") as response:
                if response.status_code == 404:
                    continue
                response.raise_for_status()
                with path.open("wb") as handle:
                    for chunk in response.iter_bytes(1024 * 1024):
                        handle.write(chunk)
        model_path = target / "model.bin"
        minimum = WHISPER_MIN_BYTES.get(size, 10 * 1024 * 1024)
        if not model_path.exists() or model_path.stat().st_size < minimum:
            with client.stream("GET", f"{base}/model.bin") as response:
                response.raise_for_status()
                tmp = target / "model.bin.part"
                with tmp.open("wb") as handle:
                    for chunk in response.iter_bytes(1024 * 1024):
                        handle.write(chunk)
                tmp.replace(model_path)
    return str(target)


def _ensure_vosk_model(model_name: str) -> Path:
    root = MODEL_DIR / "vosk"
    target = root / model_name
    if target.exists():
        return target
    root.mkdir(parents=True, exist_ok=True)
    archive = root / "vosk-model-small-es-0.42.zip"
    if not archive.exists():
        import httpx

        with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(300.0, connect=15.0)) as client:
            with client.stream("GET", VOSK_MODEL_URL) as response:
                response.raise_for_status()
                with archive.open("wb") as handle:
                    for chunk in response.iter_bytes(1024 * 1024):
                        handle.write(chunk)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest.casefold() != VOSK_MODEL_SHA256.casefold():
        archive.unlink(missing_ok=True)
        raise RuntimeError(f"SHA-256 de Vosk no coincide: {digest}")
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(root)
    archive.unlink(missing_ok=True)
    if not target.exists():
        raise RuntimeError(f"El ZIP de Vosk no creó {target}")
    return target


def _print(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def cmd_run(args: argparse.Namespace) -> int:
    import uvicorn
    from .service.app import create_app

    config = load_config()
    setup_logging(config.logging.level, config.logging.max_bytes, config.logging.backup_count)
    app = create_app(config)
    uvicorn.run(
        app,
        host=config.server.host,
        port=config.server.port,
        log_level=config.logging.level.lower(),
        access_log=False,
    )
    return 0


def _package(name: str) -> dict[str, Any]:
    spec = importlib.util.find_spec(name)
    return {"available": spec is not None}


def cmd_doctor(args: argparse.Namespace) -> int:
    config = load_config(reload=True)
    result: dict[str, Any] = {
        "python": sys.version.split()[0],
        "root": str(ROOT),
        "packages": {
            name: _package(name)
            for name in (
                "windows_capture", "dxcam", "cv2", "numpy", "sounddevice", "openwakeword",
                "vosk", "onnxruntime", "torch", "faster_whisper", "piper", "mcp", "fastapi",
                "uiautomation",
            )
        },
    }
    try:
        from .perception.windows import active_window, get_monitors

        monitors = get_monitors()
        active = active_window()
        result["monitors"] = [m.to_dict() for m in monitors]
        result["active_window"] = active.to_dict() if active else None
        result["privacy"] = {
            "cloud_images": config.privacy.cloud_images,
            "retention_days": config.privacy.retention_days,
            "allow_desktop_actions": config.privacy.allow_desktop_actions,
        }
    except Exception as exc:
        result["monitors_error"] = str(exc)
    try:
        from winrt.windows.media.ocr import OcrEngine

        result["ocr_languages"] = [
            {"tag": item.language_tag, "name": item.display_name}
            for item in OcrEngine.available_recognizer_languages
        ]
    except Exception as exc:
        result["ocr_error"] = str(exc)
    try:
        from .voice.audio import list_audio_devices

        devices = list_audio_devices()
        result["audio"] = {
            "default_input": devices.get("default_input"),
            "default_output": devices.get("default_output"),
            "inputs": [d for d in devices.get("devices", []) if d["inputs"] > 0][:8],
            "outputs": [d for d in devices.get("devices", []) if d["outputs"] > 0][:8],
            "error": devices.get("error", ""),
        }
    except Exception as exc:
        result["audio_error"] = str(exc)
    root_wake = MODEL_DIR / "openwakeword"
    root_piper = MODEL_DIR / "piper"
    result["models"] = {
        "wakeword": [p.name for p in root_wake.glob("*.onnx")] if root_wake.exists() else [],
        "vad": str(MODEL_DIR / "vad" / "silero_vad.onnx") if (MODEL_DIR / "vad" / "silero_vad.onnx").exists() else "",
        "vosk": str(MODEL_DIR / "vosk" / config.voice.vosk_model) if (MODEL_DIR / "vosk" / config.voice.vosk_model).exists() else "",
        "piper": [p.name for p in root_piper.glob("*.onnx")] if root_piper.exists() else [],
        "whisper": {
            size: str(path)
            for size in ("tiny", "base", "small", "medium")
            if (path := MODEL_DIR / f"whisper-{size}").joinpath("model.bin").exists()
        },
        "torch_installed": importlib.util.find_spec("torch") is not None,
        "vosk_package": importlib.util.find_spec("vosk") is not None,
    }
    try:
        from .perception.vlm import LocalVLM

        result["lmstudio"] = LocalVLM(config).status()
    except Exception as exc:
        result["lmstudio_error"] = str(exc)
    from .config import resolve_opencode_cli

    cli = resolve_opencode_cli(config)
    result["opencode_cli"] = {"path": cli, "exists": Path(cli).exists() or cli == "opencode"}
    result["config_valid"] = True
    _print(result)
    return 0


def cmd_capture_test(args: argparse.Namespace) -> int:
    from .capture.engine import CaptureEngine
    from .perception.ocr import ocr_image

    config = load_config(reload=True)
    if args.backend:
        config.vision.capture_backend = args.backend
    if args.monitor is not None:
        config.vision.monitor_ids = [args.monitor]
    frames: list[Any] = []

    def on_frame(monitor: Any, image: Any, ts: float) -> None:
        from .util import encode_jpeg, thumbnail_jpeg

        frames.append(
            {
                "ts": ts,
                "monitor": monitor.to_dict(),
                "width": int(image.shape[1]),
                "height": int(image.shape[0]),
                "jpeg": encode_jpeg(image, max_width=config.vision.frame_max_width, quality=80),
                "thumb": thumbnail_jpeg(image),
            }
        )

    engine = CaptureEngine(config.vision, config.capture, on_frame)
    started = time.perf_counter()
    try:
        engine.start()
        deadline = time.time() + args.seconds
        while time.time() < deadline:
            time.sleep(0.2)
    finally:
        engine.stop()
    elapsed = time.perf_counter() - started
    if not frames:
        print("No se recibieron fotogramas.")
        return 1
    last = frames[-1]
    ocr_summary = ""
    try:
        import numpy as np

        jpeg = last["jpeg"]
        image = __import__("cv2").imdecode(np.frombuffer(jpeg, dtype=np.uint8), __import__("cv2").IMREAD_COLOR)
        if image is not None:
            image = __import__("cv2").cvtColor(image, __import__("cv2").COLOR_BGR2RGB)
            ocr_result = ocr_image(image, preferred_languages=["es-ES", "en-US"], max_width=config.vision.ocr_max_width)
            ocr_summary = ocr_result.text[:500]
    except Exception as exc:
        ocr_summary = f"OCR error: {exc}"
    saved = ""
    if args.save:
        target = Path(args.save)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(last["jpeg"])
        saved = str(target)
    summary = {
        "backend": config.vision.capture_backend,
        "frames": len(frames),
        "elapsed_seconds": round(elapsed, 2),
        "fps": round(len(frames) / max(0.001, elapsed), 2),
        "last_frame": {
            "monitor": last["monitor"],
            "source_size": [last["width"], last["height"]],
            "jpeg_bytes": len(last["jpeg"]),
        },
        "ocr_preview": ocr_summary,
        "saved": saved,
        "note": "No se guardan fotogramas salvo que uses --save.",
    }
    _print(summary)
    return 0


def _read_wav_16k(path: str):
    from .voice.audio import read_wav

    return read_wav(path, 16000)[0]


def cmd_voice_check(args: argparse.Namespace) -> int:
    config = load_config(reload=True)
    if args.devices:
        from .voice.audio import list_audio_devices

        _print(list_audio_devices())
        return 0
    if args.tts:
        from .voice.audio import AudioPlayer
        from .voice.tts import PiperTTS

        tts = PiperTTS(config)
        if not tts.available:
            _print({"ok": False, "tts": tts.status()})
            return 1
        if not args.no_play:
            result = tts.speak(args.tts, player=AudioPlayer(config))
            _print(result)
        else:
            result = tts.synthesize(args.tts)
            _print(result.to_dict())
        return 0
    if args.stt:
        from .voice.stt import WhisperSTT

        stt = WhisperSTT(config)
        result = stt.transcribe(_read_wav_16k(args.stt), model_size=args.model)
        _print(result.to_dict())
        return 0 if result.text else 1
    if args.wake:
        from .voice.wake import WakeDetector
        from .voice.vosk_wake import VoskKeywordDetector
        import numpy as np

        audio = _read_wav_16k(args.wake)
        detector = WakeDetector(config)
        scores = []
        for offset in range(0, len(audio), 1280):
            chunk = audio[offset : offset + 1280]
            if len(chunk) < 1280:
                chunk = np.pad(chunk, (0, 1280 - len(chunk)))
            scores.append(detector.feed(chunk))
        vosk = VoskKeywordDetector(config)
        vosk_result = vosk.detect(audio)
        _print(
            {
                "openwakeword": {
                    "available": detector.available,
                    "error": detector.error,
                    "peak_score": round(max(scores or [0.0]), 4),
                    "threshold": config.voice.wake_threshold,
                },
                "vosk": vosk_result.to_dict(),
                "note": "Vosk gramatical es la vía exacta para «JARVIS»; openWakeWord sigue como vía rápida opcional.",
            }
        )
        return 0
    if args.record:
        from .voice.audio import Microphone
        from .voice.stt import WhisperSTT
        from .voice.vad import SileroVAD

        audio_chunks: list[Any] = []
        print(f"Grabando {args.record:.1f} s desde el micrófono configurado. No se guarda audio.")
        mic = Microphone(config, lambda frame: audio_chunks.append(frame.copy()))
        mic.start()
        time.sleep(args.record)
        mic.stop()
        import numpy as np

        audio = np.concatenate(audio_chunks) if audio_chunks else np.zeros(0, dtype=np.float32)
        stt = WhisperSTT(config)
        result = stt.transcribe(audio, model_size=args.model, beam_size=3)
        from .voice.wake import ExactWakeMatcher

        matched, token, remainder = ExactWakeMatcher.match(result.text)
        _print(
            {
                "seconds": round(len(audio) / 16000, 2),
                "stt": result.to_dict(),
                "wake_match": matched,
                "wake_token": token,
                "remainder": remainder,
                "device": mic.status(),
            }
        )
        return 0
    _print({"error": "Usa --devices, --tts, --stt, --wake o --record"})
    return 2


def cmd_setup_models(args: argparse.Namespace) -> int:
    config = load_config(reload=True)
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {}
    wake_dir = MODEL_DIR / "openwakeword"
    wake_dir.mkdir(parents=True, exist_ok=True)
    try:
        from openwakeword.utils import download_models

        download_models(model_names=["hey_jarvis_v0.1"], target_directory=str(wake_dir))
        results["openwakeword"] = sorted(p.name for p in wake_dir.glob("*.onnx"))
    except Exception as exc:
        results["openwakeword_error"] = str(exc)
    try:
        results["vad"] = _ensure_vad_model()
    except Exception as exc:
        results["vad_error"] = str(exc)
    try:
        results["vosk"] = str(_ensure_vosk_model(config.voice.vosk_model))
    except Exception as exc:
        results["vosk_error"] = str(exc)
    try:
        from piper.download_voices import download_voice

        piper_dir = MODEL_DIR / "piper"
        piper_dir.mkdir(parents=True, exist_ok=True)
        if not (piper_dir / f"{config.voice.tts_voice}.onnx").exists():
            download_voice(config.voice.tts_voice, piper_dir)
        results["piper"] = sorted(p.name for p in piper_dir.glob("*.onnx"))
    except Exception as exc:
        results["piper_error"] = str(exc)
    try:
        sizes = ["tiny", config.voice.stt_model]
        downloaded = []
        for size in dict.fromkeys(sizes):
            downloaded.append(_ensure_whisper_local(size))
        results["whisper"] = downloaded
    except Exception as exc:
        results["whisper_error"] = str(exc)
    results["vlm_instructions"] = [
        "Abre LM Studio y descarga un modelo VLM compatible (por ejemplo Qwen2.5-VL / Qwen3-VL en GGUF Q4).",
        "Carga el modelo en LM Studio; JARVIS lo detecta por /api/v0/models (type=vlm).",
        "Alternativa con consentimiento explícito: activa cloud_images y el modelo opencode/nemotron-3.5-super-vl-free.",
    ]
    results["opencode_cli"] = __import__("jarvis.config", fromlist=["resolve_opencode_cli"]).resolve_opencode_cli(config)
    ensure_token()
    _print(results)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    import httpx

    config = load_config(reload=True)
    token = ensure_token()
    try:
        response = httpx.get(
            f"http://{config.server.host}:{config.server.port}/api/status",
            headers={"X-JARVIS-Token": token},
            timeout=20.0,
        )
        response.raise_for_status()
        _print(response.json())
        return 0
    except Exception as exc:
        _print({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        return 1


def cmd_mcp_test(args: argparse.Namespace) -> int:
    sys.path.insert(0, str(ROOT / "mcp-server"))
    import server

    tools = asyncio.run(server.mcp.list_tools())
    _print(
        {
            "server": server.mcp.name,
            "count": len(tools),
            "tools": [
                {"name": tool.name, "description": tool.description}
                for tool in tools
            ],
        }
    )
    return 0


def cmd_open_dashboard(args: argparse.Namespace) -> int:
    config = load_config()
    url = f"http://{config.server.host}:{config.server.port}/dashboard"
    edge = next((path for path in EDGE_PATHS if path.exists()), None)
    if edge:
        subprocess.Popen([str(edge), f"--app={url}", "--window-size=1500,980"])
    else:
        os.startfile(url)  # type: ignore[attr-defined]
    print(url)
    return 0


def _cli_text(system: str, user: str) -> str:
    """One text completion for CLI autonomy commands."""
    from .intelligence.brain import VoiceBrain

    cfg = load_config()
    brain = VoiceBrain(cfg)
    attempts: list[str] = []
    provider = cfg.intelligence.provider
    if provider in {"opencode", "auto"} and cfg.intelligence.opencode.enabled:
        attempts.append("opencode")
    if provider in {"lmstudio", "auto"} and cfg.intelligence.lmstudio.enabled:
        attempts.append("lmstudio")
    if provider == "openai_compatible":
        attempts.append("openai_compatible")
    if not attempts:
        attempts = ["lmstudio"] if cfg.intelligence.lmstudio.enabled else []
    errors: list[str] = []
    for name in attempts:
        try:
            if name == "opencode":
                result = brain._opencode(system, user)
            elif name == "lmstudio":
                result = brain._lmstudio(system, user)
            else:
                result = brain._openai_compatible(system, user)
            if getattr(result, "text", ""):
                return result.text
            errors.append(getattr(result, "error", "") or name)
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
    return f"No puedo contactar con el modelo. Detalle: {'; '.join(errors)[:500]}"


def _cli_mission_brain(prompt: str, context: str) -> str:
    return _cli_text(
        "Eres el razonador de misiones de JARVIS. Devuelve el resultado real del paso.",
        f"Paso: {prompt}\n\nContexto:\n{context or '(ninguno)'}",
    )


def _cli_agent_brain(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> str:
    system = str(messages[0].get("content", "")) if messages else ""
    user = "\n\n".join(
        f"{message.get('role', 'user')}: {message.get('content', '')}"
        for message in messages[1:]
    )
    return _cli_text(system, user)


def _cli_stack() -> dict[str, Any]:
    from .agents import AgentRuntime, AgentScheduler, AgentStore, TeamRunner, seed_specialists
    from .config import DATA_DIR
    from .memory.semantic import SemanticMemory
    from .missions import MissionEngine, MissionStore
    from .research import ResearchRunner
    from .safety import ApprovalBroker, PathGuard, SafetyPolicy
    from .toolkit import ToolContext, ToolRegistry, register_builtin_tools

    workspace = DATA_DIR / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    paths = PathGuard([workspace])
    approvals = ApprovalBroker()
    tools = ToolRegistry(safety=SafetyPolicy(), approvals=approvals)
    register_builtin_tools(tools)
    memory = SemanticMemory()
    missions = MissionStore()
    engine = MissionEngine(
        missions,
        registry=tools,
        brain=_cli_mission_brain,
        context_factory=lambda mission, task: context,
    )
    context = ToolContext(
        workspace=workspace,
        paths=paths,
        memory=memory,
        missions=engine,
    )
    agents = AgentStore()
    seed_specialists(agents)
    runtime = AgentRuntime(
        agents,
        tools,
        brain=_cli_agent_brain,
        memory=memory,
        context_factory=lambda profile, run: ToolContext(
            workspace=workspace,
            paths=paths,
            memory=memory,
            missions=engine,
            agents=runtime,
            agent_id=profile.id,
        ),
    )
    scheduler = AgentScheduler(agents, runtime)
    team = TeamRunner(agents, runtime)
    research = ResearchRunner(
        brain=lambda prompt: _cli_text(
            "Eres un investigador riguroso. Planifica subpreguntas y no inventes fuentes.",
            prompt,
        )
    )
    return {
        "config": load_config(),
        "workspace": workspace,
        "paths": paths,
        "approvals": approvals,
        "tools": tools,
        "memory": memory,
        "missions": missions,
        "engine": engine,
        "agents": agents,
        "agent_runtime": runtime,
        "scheduler": scheduler,
        "team": team,
        "research": research,
        "context": context,
    }


def _close_stack(stack: dict[str, Any]) -> None:
    for key in ("research", "agents", "missions", "tools", "memory", "approvals"):
        component = stack.get(key)
        if component is not None:
            try:
                component.close()
            except Exception:
                pass
    try:
        stack["team"].close()
    except Exception:
        pass


def cmd_missions(args: argparse.Namespace) -> int:
    stack = _cli_stack()
    engine = stack["engine"]
    try:
        action = args.action
        if action == "list":
            _print(engine.list(status=args.status or None, limit=args.limit))
        elif action == "create":
            mission = engine.create(args.goal, title=args.title, priority=args.priority)
            if args.start:
                engine.approve(mission.id)
                engine.start(mission.id)
            _print(engine.status(mission.id))
        elif action == "show":
            _print(engine.status(args.id))
        elif action == "approve":
            engine.approve(args.id)
            _print(engine.status(args.id))
        elif action == "start":
            engine.start(args.id)
            _print(engine.status(args.id))
        elif action == "pause":
            engine.pause(args.id)
            _print(engine.status(args.id))
        elif action == "resume":
            engine.resume(args.id)
            _print(engine.status(args.id))
        elif action == "cancel":
            engine.cancel(args.id)
            _print(engine.status(args.id))
        elif action == "run":
            mission = engine.start(args.id)
            _print(engine.run_mission(mission.id).to_dict())
        elif action == "next":
            _print(engine.next_action(args.id))
        else:
            raise SystemExit(f"Acción desconocida: {action}")
        return 0
    finally:
        _close_stack(stack)


def cmd_agents(args: argparse.Namespace) -> int:
    stack = _cli_stack()
    try:
        if args.action == "list":
            _print([agent.to_dict() for agent in stack["agents"].list_agents()])
        elif args.action == "runs":
            _print(stack["agents"].list_runs(args.id, limit=args.limit))
        elif args.action == "run":
            _print(stack["agent_runtime"].run(args.id, args.prompt))
        elif args.action == "team":
            _print(stack["team"].run(args.prompt, members=args.members or None))
        else:
            raise SystemExit(f"Acción desconocida: {args.action}")
        return 0
    finally:
        _close_stack(stack)


def cmd_memory(args: argparse.Namespace) -> int:
    stack = _cli_stack()
    memory = stack["memory"]
    try:
        if args.action == "remember":
            _print(memory.remember(scope=args.scope, key=args.key, value=args.value))
        elif args.action == "search":
            _print(memory.search(args.query, scope=args.scope or None, limit=args.limit))
        elif args.action == "profile":
            _print(memory.profile(scope=args.scope, limit=args.limit))
        elif args.action == "consolidate":
            _print(memory.consolidate(args.scope or None))
        elif args.action == "forget":
            _print({"ok": memory.forget(args.id)})
        elif args.action == "stats":
            _print(memory.stats())
        else:
            raise SystemExit(f"Acción desconocida: {args.action}")
        return 0
    finally:
        _close_stack(stack)


def cmd_tools(args: argparse.Namespace) -> int:
    stack = _cli_stack()
    try:
        if args.action == "list":
            _print(stack["tools"].list())
        else:
            _print(stack["tools"].recent_runs(args.limit))
        return 0
    finally:
        _close_stack(stack)


def cmd_research(args: argparse.Namespace) -> int:
    stack = _cli_stack()
    research = stack["research"]
    try:
        if args.action == "run":
            _print(research.run(args.question))
        elif args.action == "list":
            _print(research.list(args.limit))
        elif args.action == "show":
            _print(research.get(args.id))
        else:
            raise SystemExit(f"Acción desconocida: {args.action}")
        return 0
    finally:
        _close_stack(stack)


def cmd_autonomy(args: argparse.Namespace) -> int:
    stack = _cli_stack()
    try:
        _print(
            {
                "missions": stack["missions"].stats(),
                "agents": stack["agents"].stats(),
                "memory": stack["memory"].stats(),
                "tools": stack["tools"].stats(),
                "approvals": stack["approvals"].stats(),
            }
        )
        return 0
    finally:
        _close_stack(stack)


def cmd_cu(args: argparse.Namespace) -> int:
    import httpx

    cfg = load_config()
    token = ensure_token()
    url = f"http://{cfg.server.host}:{cfg.server.port}/api/cu/run"
    try:
        with httpx.Client(timeout=httpx.Timeout(300.0, connect=5.0)) as client:
            response = client.post(
                url,
                json={"goal": args.goal, "max_steps": args.steps},
                headers={"X-JARVIS-Token": token},
            )
            response.raise_for_status()
            _print(response.json())
        return 0
    except Exception as exc:
        print(f"Computer-use requiere el servicio JARVIS en marcha: {exc}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="jarvis", description="JARVIS Desktop Vision & Voice")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="Ejecutar el servicio JARVIS y el dashboard local")
    run.set_defaults(func=cmd_run)
    doctor = sub.add_parser("doctor", help="Diagnóstico de entorno, modelos y dispositivos")
    doctor.set_defaults(func=cmd_doctor)
    capture = sub.add_parser("capture-test", help="Prueba real de captura y OCR (sin persistir por defecto)")
    capture.add_argument("--seconds", type=float, default=5.0)
    capture.add_argument("--monitor", type=int, default=None)
    capture.add_argument("--backend", choices=["auto", "wgc", "dxgi"], default=None)
    capture.add_argument("--save", default="", help="Ruta JPEG opcional; se guarda la imagen completa")
    capture.set_defaults(func=cmd_capture_test)
    voice = sub.add_parser("voice-check", help="Diagnóstico de micrófono, wake, STT y TTS")
    voice.add_argument("--devices", action="store_true")
    voice.add_argument("--tts", type=str, default="")
    voice.add_argument("--no-play", action="store_true")
    voice.add_argument("--stt", type=str, default="")
    voice.add_argument("--wake", type=str, default="")
    voice.add_argument("--record", type=float, default=0.0)
    voice.add_argument("--model", type=str, default="")
    voice.set_defaults(func=cmd_voice_check)
    setup = sub.add_parser("setup-models", help="Descargar modelos locales de wake, TTS y Whisper")
    setup.set_defaults(func=cmd_setup_models)
    status = sub.add_parser("status", help="Consultar el estado del servicio local")
    status.set_defaults(func=cmd_status)
    mcp_test = sub.add_parser("mcp-test", help="Listar las herramientas del servidor MCP")
    mcp_test.set_defaults(func=cmd_mcp_test)
    dash = sub.add_parser("dashboard", help="Abrir el dashboard en una ventana de Edge")
    dash.set_defaults(func=cmd_open_dashboard)

    missions = sub.add_parser("missions", help="Misiones persistentes: crear, ejecutar, reanudar")
    missions_sub = missions.add_subparsers(dest="action", required=True)
    m_list = missions_sub.add_parser("list")
    m_list.add_argument("--status", default="")
    m_list.add_argument("--limit", type=int, default=50)
    m_create = missions_sub.add_parser("create")
    m_create.add_argument("goal")
    m_create.add_argument("--title", default="")
    m_create.add_argument("--priority", type=int, default=5)
    m_create.add_argument("--start", action="store_true")
    for name in ("show", "approve", "start", "pause", "resume", "cancel", "run", "next"):
        item = missions_sub.add_parser(name)
        item.add_argument("id")
    missions.set_defaults(func=cmd_missions)

    agents = sub.add_parser("agents", help="Agentes especializados y sus ejecuciones")
    agents_sub = agents.add_subparsers(dest="action", required=True)
    agents_sub.add_parser("list")
    a_runs = agents_sub.add_parser("runs")
    a_runs.add_argument("id")
    a_runs.add_argument("--limit", type=int, default=20)
    a_run = agents_sub.add_parser("run")
    a_run.add_argument("id")
    a_run.add_argument("prompt")
    a_team = agents_sub.add_parser("team")
    a_team.add_argument("prompt")
    a_team.add_argument("--members", nargs="*", default=[])
    agents.set_defaults(func=cmd_agents)

    memory = sub.add_parser("memory", help="Memoria semántica duradera")
    memory_sub = memory.add_subparsers(dest="action", required=True)
    mem_remember = memory_sub.add_parser("remember")
    mem_remember.add_argument("key")
    mem_remember.add_argument("value")
    mem_remember.add_argument("--scope", default="user")
    mem_search = memory_sub.add_parser("search")
    mem_search.add_argument("query")
    mem_search.add_argument("--scope", default="")
    mem_search.add_argument("--limit", type=int, default=8)
    mem_profile = memory_sub.add_parser("profile")
    mem_profile.add_argument("--scope", default="user")
    mem_profile.add_argument("--limit", type=int, default=20)
    mem_consolidate = memory_sub.add_parser("consolidate")
    mem_consolidate.add_argument("--scope", default="")
    mem_forget = memory_sub.add_parser("forget")
    mem_forget.add_argument("id")
    memory_sub.add_parser("stats")
    memory.set_defaults(func=cmd_memory)

    tools = sub.add_parser("tools", help="Herramientas registradas y auditoría")
    tools_sub = tools.add_subparsers(dest="action", required=True)
    tools_sub.add_parser("list")
    t_runs = tools_sub.add_parser("runs")
    t_runs.add_argument("--limit", type=int, default=30)
    tools.set_defaults(func=cmd_tools)

    research = sub.add_parser("research", help="Investigación profunda con citas verificadas")
    research_sub = research.add_subparsers(dest="action", required=True)
    r_run = research_sub.add_parser("run")
    r_run.add_argument("question")
    r_list = research_sub.add_parser("list")
    r_list.add_argument("--limit", type=int, default=20)
    r_show = research_sub.add_parser("show")
    r_show.add_argument("id")
    research.set_defaults(func=cmd_research)

    autonomy = sub.add_parser("autonomy", help="Resumen de misiones, agentes, memoria y permisos")
    autonomy.set_defaults(func=cmd_autonomy)
    cu = sub.add_parser("cu", help="Computer-use local: observar, actuar y verificar")
    cu.add_argument("goal")
    cu.add_argument("--steps", type=int, default=6)
    cu.set_defaults(func=cmd_cu)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
