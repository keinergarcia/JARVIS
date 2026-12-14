# Arquitectura

## Vista general

```
Windows 11
  ├─ WGC (windows-capture) / DXGI (dxcam)
  │    └─ frame RGB → JPEG/thumb → FrameBuffer (imagen completa, sin filtros)
  │                                  ├─ ChangeDetector (64×36 + dHash)
  │                                  ├─ SQLite (keyframes selectivos)
  │                                  └─ OCR nativo / UIA / VLM bajo demanda
  ├─ Micrófono (sounddevice 16 kHz)
  │    └─ VAD Silero ONNX → Vosk KWS (JARVIS) → comando → VoiceBrain → Piper lazy
  │       (openWakeWord opcional; Whisper solo tras el wake)
  └─ FastAPI 127.0.0.1:8765
       ├─ REST + WebSocket → dashboard Edge
       ├─ MCP stdio (16 herramientas) → OpenCode
       └─ token local + CSP + Host check
```

## Módulos

### Captura (`jarvis/capture`)
- `engine.py`: hilos por monitor; WGC primario; fallback DXGI; `capture_once` para peticiones bajo demanda; límite duro de 5 fps para proteger CPU/GPU.
- `ring.py`: búfer circular de JPEG+thumbnail por monitor; `ChangeDetector` con score visual, dHash y keyframes periódicos.
- La captura no depende de que haya una conversación de OpenCode.

### Percepción (`jarvis/perception`)
- `privacy.py` eliminado: no hay clasificación ni redacción de ventanas. Visión completa.
- `windows.py`: monitores, ventana activa, listado de ventanas, foco, DPI awareness.
- `ocr.py`: Windows Media OCR asíncrono; idioma español; cajas de línea.
- `uia.py`: árbol UIA limitado (profundidad/nodos), valores y texto.
- `vlm.py`: router LM Studio local / OpenCode opt-in; usa la imagen completa sin filtros.
- `analyzer.py`: prompt con OCR/UIA/ventana; instrucciones anti-prompt-injection; almacena análisis.

### Memoria (`jarvis/memory`)
SQLite WAL con:
- `events` + `events_fts` (FTS5, unicode61, sin diacríticos).
- `frames` (JPEG completo + thumb + sha256), `ocr`, `analyses`, `voice_turns`, `actions`.
- Retención por días y límite de frames; purga periódica.
- Búsqueda de historial por eventos y OCR; no expone imágenes por MCP salvo petición explícita.

### Voz (`jarvis/voice`)
- `audio.py`: micrófono 16 kHz con resample, reproductor block-based con `stop()` no bloqueante, dispositivos.
- `vad.py`: Silero VAD ONNX sin torch; segmentador configurable con pre-roll de 400 ms, silencio de 1200 ms, frases de hasta 45 s y modo barge-in.
- `echo.py`: detector de eco por correlación de envolvente entre el PCM reproducido y el micrófono; permite barge-in sin autoactivación.
- `vosk_wake.py`: gramática Vosk para «JARVIS» + free-decode del resto de la frase; CPU-only, modelo español ~45 MB.
- `wake.py`: Vosk exacto como vía primaria, openWakeWord opcional, `ExactWakeMatcher` para variantes. Si el resto de la frase no parece un comando, `manager.py` re-transcribe el segmento con Whisper bajo demanda.
- `stt.py`: faster-whisper lazy, CPU int8; `small` local (`models/whisper-small`) con hotwords y normalización de audio, solo se carga tras el wake. Se libera por inactividad.
- `tts.py`: Piper lazy; síntesis WAV en memoria, efectos de sala/compresión sutiles y reproducción por frases.
- Personalidad en `intelligence/brain.py`: J.A.R.V.I.S. formal, irónico y preciso; saludo `¿Qué necesita, señor?`.
- `manager.py`: máquina de estados `idle → listening → processing → speaking → interrupted/follow_up`; STT y modelo en hilos aparte, generaciones cancelables, barge-in por VAD, TTS cancelable y cola de audio drenada al interrumpir. Al despertar sin comando en la misma frase, reproduce `wake_prompt` («¿Qué necesita, señor?») y vuelve a escuchar.
- `service/overlay.py`: cápsula siempre visible para operación en segundo plano (MIC/CAP, menú, abrir dashboard, detener).

El micrófono permanece abierto durante `SPEAKING` para detectar barge-in. No hay AEC acústico completo: `EchoGuard` compara la envolvente del audio reproducido con la del micrófono y descarta el eco; si el usuario habla por encima, la energía/correlación cambia y se interrumpe.

### Inteligencia (`jarvis/intelligence`)
- Intenciones locales: hora, monitores, ventana activa, historial, stop, texto de pantalla, análisis visual, acciones, control de observación («activa/reanuda la visión», «pausa/desactiva la observación», «¿me ves?»).
- Proveedores: OpenCode CLI (DeepSeek), LM Studio, OpenAI-compatible; fallback y errores explícitos.
- Contexto de pantalla marcado como no confiable; nunca se obedecen instrucciones del OCR.
- Sin restricciones de contenido en las respuestas; solo se mantienen las barreras de seguridad (aprobación de acciones, nube opt-in y anti-inyección). No existe redacción de ventanas.
- Sesión OpenCode persistente configurable; sin herramientas para respuestas de voz.

### Automatización (`jarvis/automation`)
- Allowlist: `focus_window`, `type_text`, `send_keys`, `click`, `scroll`.
- Desactivada por defecto; cada acción crea una solicitud y espera aprobación en el dashboard.
- Sin shell, sin ejecución de comandos, sin descarga de archivos.
- Sin bloqueos por ventana o coordenada; toda acción sigue requiriendo aprobación.

### API (`jarvis/service`)
- FastAPI; bind loopback; token local; Host allowlist; CSP.
- WebSocket con snapshot/status/eventos; reconexión del dashboard.
- `/api/stream`: MJPEG multipart desde el búfer de fotogramas completos; no fuerza capturas si la observación está en pausa. El dashboard lo usa a 5 fps.
- `/api/maintenance` y `/api/maintenance/cleanup`: estado y liberación forzada de LM Studio/Whisper. El hilo de mantenimiento descarga el VLM tras 180 s sin uso.
- Dashboard servido con token inyectado en `<meta>`; modo «JARVIS hablando» con reactor central y onda de audio.
- `system/stop` cierra captura, micrófono, TTS y proceso.

### Integración OpenCode
- `mcp-server/server.py`: `MCPServer` de MCP Python 2.3; stdio; 16 herramientas + 2 recursos.
- `skills/jarvis-desktop/SKILL.md`: instrucciones para agentes.
- `opencode-plugin/`: plugin V2 compilado; tools `jarvis.desktop_status` y `jarvis.privacy_status`; comando `/jarvis-context`.
- `.opencode/opencode.jsonc`: MCP `jarvis`, skills y plugin con rutas absolutas del equipo.

### Autonomía (`jarvis/missions`, `jarvis/toolkit`, `jarvis/agents`, `jarvis/safety`)
- `missions/`: misiones persistentes con DAG, presupuesto, checkpoints, reintentos y recuperación tras reinicio. El motor ejecuta una tarea lista a la vez y escribe cada transición en SQLite.
- `toolkit/`: registro de herramientas con JSON Schema, tiers `safe/monitor/ask/block`, aprobaciones y auditoría (`tool_runs`). Incluye archivos sandbox, memoria, misiones, ventanas, pantalla, `fetch_url` con SSRF y `research`.
- `agents/`: perfiles con allowlist y presupuesto, bucle ReAct acotado, especialistas (`Jarvis`, `Researcher`, `Coder`, `Vision`, `Automator`, `Memory`, `Critic`) y rutinas programadas.
- `memory/semantic.py`: hechos y episodios con FTS5/BM25, deduplicación, supersesión, consolidación y embeddings opcionales.
- `research/`: pipeline `PLAN → INVESTIGATE → WRITE → VERIFY`; las citas se comprueban en código contra la página guardada.
- `intelligence/gateway.py`: gateway OpenAI-compatible/Ollama con routing por tarea, cooldown, latencia y coste.
- `runtime/residency.py`: presupuesto de VRAM y carga/descarga de modelos LM Studio.
- `safety/`: `SafetyPolicy` (lista negra > lista blanca > tier), `PathGuard` y `ApprovalBroker` durable. El modelo no puede confirmar sus propias acciones destructivas.

Detalle completo y referencia de API/CLI en [`docs/AUTONOMY.md`](AUTONOMY.md).

## Flujo de un fotograma

1. WGC/DXGI entrega RGB.
2. Se obtiene la ventana activa y se conservan título y proceso completos.
3. Se usa la imagen completa: no hay redacción de ventanas.
4. Se codifica JPEG 1600 px + thumbnail; la imagen original no se persiste.
5. Se calcula score/dHash; si hay cambio o keyframe, se guarda en SQLite y se publica un evento.
6. Se programa OCR a resolución completa (máx. 2560) en un pool de 2 hilos; se deduplica texto similar.
7. UIA se refresca cada 15 s en segundo plano.
8. Bajo petición MCP/API, se lee el último frame completo y se envía al VLM local, con OCR/UIA como contexto.

## Presupuesto de VRAM

- VLM local 9B Q4_K_M: ~6,2 GB (contexto 4096, offload 85 %), medido.
- Whisper: CPU y carga bajo demanda.
- Vosk/Silero ONNX: CPU; ~45 MB + 1,8 MB; sin torch. Piper también lazy.
- LM Studio puede descargar el modelo por TTL. No cargar un segundo VLM grande.
- El dashboard Edge consume GPU 2D; con 8 GB conviene cerrar juegos/otras cargas.

## Modos de fallo

- LM Studio apagado → `jarvis_analyze_screen` devuelve error explícito; OCR/UIA siguen funcionando.
- Sin micrófono → la voz queda `unavailable`; captura/MCP siguen.
- Sin modelos Piper/Whisper → TTS/STT devuelven error, no respuestas falsas.
- Cualquier ventana se analiza completa; no hay redacción ni bloqueo del VLM.
- WGC falla → fallback DXGI por monitor.
- WebSocket cae → el dashboard reconecta; el estado sigue por REST.
