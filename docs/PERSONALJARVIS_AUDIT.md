# Auditoría técnica: PersonalJarvis vs JARVIS

Fecha: 2026-12-08. Repositorio auditado: [tbckdev/PersonalJarvis](https://github.com/tbckdev/PersonalJarvis), commit `bfc177a` (v3.1.1, 2026-10-10). Clone superficial en `C:\Users\Keine\Desktop\PROYECTOS\PersonalJarvis-audit` con `--filter=blob:none` y sparse checkout de `jarvis/`, `docs/*.md`, `pyproject.toml`, licencias y AGENTS; no se descargaron los 1,35 GB de arte/assets.

## 1. Resumen ejecutivo

**Estrategia recomendada: B — mantener la arquitectura JARVIS actual y adaptar selectivamente componentes de PersonalJarvis.**

No conviene usar PersonalJarvis como base (A) ni ejecutarlo como servicio principal (C):

- PersonalJarvis es una super-app de escritorio (Agentic IDE, Verse 3D, marketplace, telefonía, WebView) con **1.626 archivos Python (27,3 MB de código)**, **11.180 archivos**, **1,35 GB de repositorio** y **~106 líneas de dependencias directas** en `pyproject.toml`.
- Su instalación base es **cloud-first**; la voz local es un extra con un motor separado que usa **torch, pocket-tts, Parakeet 0.6B int8 (~487 MB) y SmartTurn (~8,7 MB)**. Es más pesado que nuestro pipeline actual y no cumple el objetivo de ligereza.
- Nuestro JARVIS ya tiene lo que PersonalJarvis no tiene como núcleo: captura WGC/DXGI, OCR nativo, UIA, VLM local, MCP, Skill y plugin OpenCode funcionando, con pruebas reales.
- PersonalJarvis sí aporta dos piezas muy valiosas y Apache-2.0: **Silero VAD directo con ONNX sin torch** y **wake word Vosk KWS por gramática, CPU-only, para palabras arbitrarias**. Un spike nuestro con Vosk español detectó «Jarvis» a **0,016× tiempo real**.

La migración correcta es quirúrgica: quitar torch, sustituir el fallback Whisper siempre encendido por Vosk, y adoptar conceptos de endpointer/riesgo/OpenCode sin copiar el motor completo.

## 2. Auditoría de PersonalJarvis

### 2.1 Qué es

- App de escritorio + servidor, Python `>=3.11,<3.15`, licencia **Apache-2.0** desde v2.0 (1.x sigue MIT), copyright Ruben Lütke y contribuidores.
- UI WebView/PyWebView, Agentic IDE con terminales para Claude Code, Codex, OpenCode, Kimi, Cursor, etc.
- Voz con wake word, conversaciones, dictado, llamadas, barge-in, proveedores cloud y locales.
- Computer use, plugins, marketplace, MCP, skills, memoria wiki, agentes persistentes y rutinas.
- Actualización reciente, CI amplia y documentación extensa (444 archivos Markdown); mantenimiento activo, pero superficie enorme.

### 2.2 Arquitectura relevante

| Área | Implementación real | Archivos clave |
| --- | --- | --- |
| Núcleo | Protocolos, EventBus, `ToolExecutor`, risk tiers, config Pydantic | `jarvis/core/protocols.py`, `jarvis/core/bus.py`, `jarvis/safety/` |
| Wake | openWakeWord opcional + **Vosk grammar KWS** + RollingWhisper | `jarvis/plugins/wake/vosk_kws_provider.py` (122 KB), `openwakeword_provider.py` |
| VAD | Silero VAD v6 en ONNX Runtime, sin torch | `jarvis/voice_engine/vad.py`, `jarvis/assets/vad/` |
| Voz local | Worker separado, Parakeet TDT 0.6B int8, SmartTurn, Piper/sherpa-onnx | `jarvis/voice_engine/` (31 archivos), `plugins/stt/fwhisper.py`, `plugins/tts/piper_local.py` |
| STT nube/otros | Groq, Deepgram, Gemini, OpenAI, OpenRouter | `jarvis/plugins/stt/` |
| TTS | ElevenLabs, Cartesia, Inworld, Gemini, Grok, Piper local | `jarvis/plugins/tts/` |
| Computer use | motor de 90 KB, target guard, verificación, ledger, diálogos | `jarvis/cu/` (25 archivos) |
| Agentic IDE | Multiplexor de CLIs, sesiones, transcriptores, Git, archivos | `jarvis/agentic_ide/` (78 archivos, 1,9 MB; `session.py` 398 KB) |
| OpenCode | `opencode run --format json`, NDJSON, resume por sesión, permisos | `jarvis/agent_chat/runner_cli.py`, `agent_sessions.py`, `permissions.py` |
| MCP | Cliente/host + servidor de herramientas propio con risk gate | `jarvis/mcp/` (20 archivos) |
| Skills | 127 archivos, matching, autoría, eval, inyección de prompts | `jarvis/skills/` |
| Memoria | SQLite FTS5 BM25 + wiki + core memory | `jarvis/memory/` (83 archivos) |
| Plugins | 127 archivos, marketplace y entry points | `jarvis/plugins/` |
| Licencia | Apache-2.0 + NOTICE + TRADEMARK | `LICENSE`, `NOTICE`, `TRADEMARK.md`, `docs/licensing.md` |

### 2.3 Wake word: el hallazgo más importante

`vosk_kws_provider.py` implementa un detector **word-agnostic** con Vosk:

- Modelo pequeño por idioma (~45 MB; español `vosk-model-small-es-0.42`), Vosk ~7 MB, Apache-2.0, CPU, sin GPU ni torch.
- Reconocedor con **gramática restringida** a la frase de activación + `[unk]`; cualquier palabra configurable, sin entrenamiento por usuario.
- Segunda etapa de **free-decode** sobre el audio candidato para confirmar la palabra y evitar falsos positivos (su diseño reporta 79-100 % recall y 0/0/0 % falsos en ambiente/silencio/ventana en su calibración).
- Su docstring reporta ~0,05× tiempo real de CPU y 96 % con pronunciación difícil alemana.
- Comprobación de energía y forma, no solo transcripción (AP-27).
- Código muy grande (122 KB) y acoplado a sus protocolos, constantes y locks nativos; **no conviene copiarlo entero**.

**Spike propio (2026-12-08, modelo español, audio Piper TTS):**

| Audio | Modo | Texto | RTF CPU |
| --- | --- | --- | --- |
| «Jarvis» | gramática `["jarvis","[unk]"]` | `jarvis` | **0,018** |
| «Jarvis abre la calculadora» | gramática | `jarvis` | **0,016** |
| «Jarvis abre la calculadora» | free decode | `jarvis abre la calculadora` | 0,105 |
| «Hola, ¿cómo estás hoy?» | gramática | vacío | 0,016 |
| «Hola, ¿cómo estás hoy?» | free decode | `hola cómo estás hoy` | 0,092 |

Conclusión: la gramática es ideal para el **wake siempre encendido**; el free-decode se ejecuta solo cuando hay candidato, para confirmar y recuperar el resto de la frase («abre la calculadora»). En la Fase 1 sustituyó a nuestro fallback anterior (VAD + Whisper tiny siempre escuchando) y redujo CPU/RAM.

### 2.4 VAD sin torch

`jarvis/voice_engine/vad.py` implementa Silero VAD v6 directamente sobre ONNX Runtime, con estado recurrente y contexto de 64 muestras. Su `pyproject.toml` documenta explícitamente que eliminaron el paquete `silero-vad` porque arrastraba torch. Nuestro proyecto usaba `silero-vad==6.3`, que instalaba **torch (513,7 MB en disco)**; ya fue retirado en la Fase 1. Es la mejora de ligereza más clara e inmediata.

### 2.5 Motor de voz completo: no adoptar

`jarvis/voice_engine/` es técnicamente excelente (worker aislado, barge-in 160 ms, SmartTurn, chunker de cláusulas, streaming, locks por motor, selftest real), pero:

- Usa un **entorno Python 3.12 separado** con `torch==2.14.1`, `pocket-tts`, `sherpa-onnx`, Parakeet 0.6B int8 (~487 MB) y SmartTurn (~8,7 MB).
- Está diseñado para su app WebView y sus protocolos; adoptarlo entero duplicaría motores y añadiría cientos de MB.
- Nuestro objetivo es un asistente de escritorio ligero con Whisper small/tiny y Piper; no necesitamos un segundo motor de voz.

Sí conviene adaptar ideas: Endpointer con histéresis, `early_stt`, `ClauseChunker`, normalización de ganancia para micrófonos silenciosos y el modelo de interrupción (sin su AEC de navegador).

### 2.6 Computer use y seguridad: adaptar conceptos, no el motor

- `jarvis/cu/engine.py` (90 KB), `target_guard.py`, `verify.py`, `ledger.py`, `system_dialogs.py`.
- `RiskTierEvaluator`: blacklist > whitelist > herramienta; tiers `safe/monitor/ask/block`; matching por `fnmatch` del nombre + argumentos, con patrones extra.
- `ApprovalWorkflow`: futuros por `trace_id`, primera decisión gana, timeout seguro; aprobación por UI/Toast/voz.
- `target_guard`: firma de ventana en primer plano + rect antes/después de una acción; evita clics en una ventana equivocada.

Nuestro `DesktopAutomation` ya tiene allowlist y aprobación en el dashboard. Faltan: niveles de riesgo declarativos, verificación de foco antes/después, ledger de auditoría y patrones blacklist/whitelist. Se pueden añadir sin copiar su motor.

### 2.7 Agentic IDE: no adoptar

78 archivos, 1,9 MB, `session.py` de 398 KB, terminales PTY, transcripciones de 9 CLIs, Git/worktrees, layout, 3D, marketplace. Es un producto dentro del producto. Aporta valor si el usuario quiere orquestar varios agentes en paralelo, pero no es necesario para el JARVIS actual y rompe el objetivo de ligereza. Si se quisiera, la opción C (servicio independiente) sería preferible a integrarlo.

### 2.8 OpenCode

Su integración es de **host**: lanza `opencode run --format json`, parsea NDJSON (`step_start`, `text`, `tool_use`, `step_finish`, `error`), conserva `--session`, descubre sesiones en SQLite y mapea modos de permiso. Nuestro JARVIS ya usa el mismo CLI y tiene MCP/Skill/plugin cargados; no hay que sustituir nada. Se puede mejorar nuestro parser con sus patrones de eventos, timeout y permisos.

### 2.9 MCP, Skills, memoria, plugins

- **MCP**: PersonalJarvis es cliente y servidor. Su servidor expone memoria/skills con risk gate y protección de profundidad (`JARVIS_MCP_DEPTH`). Nuestro servidor MCP ya expone 16 herramientas; mantenerlo. Adoptar ideas de depth/limits y risk gate.
- **Skills**: 127 archivos con matching/autoría/evals. OpenCode ya tiene un sistema de Skills nativo y nuestra skill funciona; no duplicar.
- **Memoria**: SQLite FTS5 BM25 por mensaje + wiki + core memory. Nuestro `MemoryStore` ya usa FTS5 y eventos visuales; se puede añadir BM25/log de conversación, pero no es prioritario.
- **Plugins/marketplace**: 127 archivos/2 MB y un mercado; no encaja con un servicio local ligero.
- **Computer use**: conceptos de riesgo/verificación, no el motor.

### 2.10 Licencia y atribución

- Apache-2.0 desde v2.0; releases 1.x siguen MIT. Al adaptar código hay que:
  - incluir `LICENSE` y `NOTICE` de PersonalJarvis;
  - marcar los archivos modificados;
  - conservar avisos de copyright;
  - no usar nombres, logos, iconos, mascotas ni identidad visual de PersonalJarvis;
  - añadir un descargo de no afiliación (su `TRADEMARK.md` lo exige para su marca; nuestro proyecto debe tener el suyo).
- El fallback de Piper: PersonalJarvis no usa `piper1-gpl` (GPL-3); carga voces ONNX con `sherpa-onnx` (Apache-2.0). Nuestro `piper-tts` actual puede introducir obligaciones GPL al distribuir; conviene evaluar `sherpa-onnx` como reemplazo.
- Vosk y los modelos pequeños son Apache-2.0; Silero VAD es MIT; SmartTurn BSD-2-Clause; Parakeet CC-BY-4.0 (no lo usamos).

## 3. Auditoría de JARVIS actual

| Capacidad | Estado | Evidencia |
| --- | --- | --- |
| Captura WGC/DXGI todos los monitores | Funcional | 2560×1440, 277 frames, 0 errores |
| Metadatos completos sin redacción | Funcional | Pruebas y captura fullscreen |
| Búfer, cambios, keyframes, SQLite/FTS5 | Funcional | 21 tests |
| OCR nativo es-ES | Funcional | 7-12 ms fixture; ~40 ms pantalla |
| UIA, ventana activa | Funcional | MCP state real |
| VLM local LM Studio | Funcional | Leyó `4729-GAMMA`; analizó dashboard |
| VLM OpenCode opt-in | Funcional | Nemotron VL leyó fixture |
| Voz: VAD, wake, STT, TTS, estados | Funcional en componentes | Audio inyectado; TTS/STT verificados |
| Micrófono físico SteelSeries | **Bloqueado por hardware/routing** | –50 dBFS en MME/WASAPI/DirectSound |
| Cerebro DeepSeek vía OpenCode | Funcional | 1,38 s |
| MCP + Skill + plugin OpenCode | Funcional | `jarvis connected`, `jarvis.desktop` |
| Dashboard/WebSocket | Funcional | Snapshot, preview, controles |
| Acciones con aprobación | Funcional y desactivado por defecto | Rechazo seguro verificado |
| Instalador Inno Setup | Compila | `dist\JARVIS-Setup-0.1.0.exe` |
| Tests | 21 passed | `pytest -q` |

**Puntos débiles propios:**

1. `silero-vad` arrastraba **torch 513,7 MB** y RAM/tiempo de importación. **Corregido en Fase 1 con VAD ONNX directo.**
2. El fallback exacto usaba **Whisper tiny siempre escuchando**; consumía CPU y podía alucinar con silencio. **Corregido en Fase 1 con Vosk KWS; Whisper solo se carga tras el wake o para un resto ambiguo.**
3. `piper-tts` puede tener implicaciones GPL al distribuir; evaluar sherpa-onnx.
4. VLM 9B ocupa ~6,2 GB VRAM; para 8 GB conviene un 3B/4B y carga bajo demanda.
5. Sin AEC real; `EchoGuard` por envolvente cubre el barge-in normal.
6. El micrófono SteelSeries Sonar no entrega señal; es un bloqueo de configuración, no del código.

## 4. Comparación de estrategias

| Criterio | A. Fork PersonalJarvis | B. Mantener JARVIS + adaptar | C. PersonalJarvis como servicio |
| --- | --- | --- | --- |
| Mantenimiento | Muy alto: 1.626 archivos, upstream rápido, merge continuo | **Medio/bajo**: cambios quirúrgicos y testeables | Alto: dos apps, dos instaladores, API/MCP |
| Complejidad | Muy alta | **Baja/media** | Alta |
| Rendimiento | Pesado (WebView, 1,35 GB, torch, 3D, marketplace) | **Ligero**; podemos quitar torch | Peor: duplica voz/captura/automatización |
| Compatibilidad Windows 11 | Buena, pero muchas dependencias | **Ya verificada** | Buena, pero más superficie |
| Ampliabilidad | Máxima, pero acoplada a su producto | **Alta** en nuestro dominio | Media, dos contratos |
| Licencia | Apache-2.0 (obligaciones NOTICE) | **Apache-2.0 con atribución selectiva** | Apache-2.0 + integración |
| Riesgo de romper lo actual | Muy alto | **Bajo** | Medio/alto |
| Veredicto | Rechazada | **Seleccionada** | Solo optional para Agentic IDE |

## 5. Tabla de reutilización

| Componente | Decisión | Justificación |
| --- | --- | --- |
| Silero VAD ONNX sin torch | **Adaptar ya** | Elimina torch y acelera arranque; 2,3 MB |
| Vosk KWS gramática | **Adaptar ya** | Wake exacto CPU, 45 MB, 0,016× RTF; ideal para «JARVIS» |
| Free-decode de confirmación/resto | **Adaptar** | Confirma wake y recupera «abre la calculadora» |
| Endpointer/histéresis/early STT | **Adaptar** | Menor latencia y mejor barge-in |
| WakeGainNormalizer | **Adaptar** | Micrófonos silenciosos; relevante para Sonar |
| ClauseChunker / TTS por frases | **Adaptar concepto** | Ya tenemos split por frases; su versión es más fina |
| Motor de voz completo (worker, Parakeet, torch, pocket-tts) | **No** | Pesado y duplica nuestro stack |
| Piper vía sherpa-onnx | **Evaluar** | Apache-2.0, evita GPL y reutiliza onnxruntime |
| faster-whisper provider | **Mantener el nuestro** | Ya funciona; benchmark Vosk vs Whisper para comandos |
| Computer-use engine (90 KB) | **No copiar** | Nuestro alcance es allowlist + dashboard |
| Risk tiers, approval workflow, target guard, ledger | **Adaptar conceptos** | Mejora real de seguridad con poco código |
| Agentic IDE | **No** | Producto aparte; 78 archivos, PTY, 3D, marketplace |
| OpenCode runner NDJSON/resume/permisos | **Adaptar parser/patrones** | Nuestro CLI ya funciona; robustez |
| MCP server de PersonalJarvis | **No copiar; mantener el nuestro** | 16 herramientas ya verificadas |
| Skills/marketplace/plugins | **No** | OpenCode ya resuelve skills; marketplace no es objetivo |
| Memoria FTS5 BM25/wiki | **Adaptar BM25 opcional** | Nuestro store ya tiene FTS5; wiki no es prioritario |
| Captura/visión | **Mantener la nuestra** | WGC/DXGI + OCR/UIA + VLM propios |
| UI/identidad/mascotas | **No** | Licencia de marca; usar nuestra identidad |

## 6. Arquitectura definitiva propuesta

```
JARVIS propio (se mantiene)
├── capture/         WGC + DXGI, ring, cambios, privacidad
├── perception/      OCR nativo, UIA, VLM local/opt-in
├── memory/          SQLite FTS5 (eventos, OCR, frames, voz, acciones)
├── voice/
│   ├── vad.py       Silero ONNX sin torch (adaptado)
│   ├── wake.py      Vosk KWS gramática + free-decode confirm (adaptado)
│   ├── stt.py       faster-whisper small/tiny (comandos, bajo demanda)
│   ├── tts.py       Piper (o sherpa-onnx Piper, fase 2)
│   └── manager.py   estados, follow-up, barge-in, mute
├── intelligence/    DeepSeek/OpenCode + LM Studio + intenciones locales
├── automation/      allowlist + risk tiers + aprobación dashboard
├── service/         FastAPI/WebSocket, métricas, token
├── mcp-server/      16 herramientas MCP
├── opencode-plugin/ plugin V2
└── skills/          skill jarvis-desktop
```

No se duplica ni se sustituye el núcleo que ya funciona. PersonalJarvis se usa como **fuente de componentes y patrones**, con atribución Apache-2.0.

## 7. Plan de migración

### Fase 1 — Ligereza de voz (prioridad máxima)

1. Sustituir `silero-vad` por un wrapper ONNX directo (ported/adapted de PersonalJarvis o implementación equivalente), con tests de probabilidad y segmentación.
2. Añadir `vosk==0.3.44` + modelo español 0.42; implementar detector de wake por gramática y free-decode de confirmación/resto.
3. Eliminar `Whisper tiny` del camino siempre encendido; mantener faster-whisper `small` solo para comandos tras el wake.
4. Medir antes/después: CPU idle, CPU durante habla, RAM del proceso, tiempo de arranque, tamaño instalado, latencia de wake y falsos positivos.
5. Criterio de aceptación: «Jarvis, ¿qué hora es?» funciona con micrófono real; no regresan MCP/Skill/plugin; 21+ tests verdes; torch desaparece del entorno (si no se usa para otra cosa).

### Fase 2 — STT de comandos y TTS

1. Benchmark Vosk free-decode vs faster-whisper small/tiny con 20-50 comandos españoles reales (hora, ventana, pantalla, cálculo, historial).
2. Elegir el más preciso dentro del presupuesto de CPU/RAM. Vosk puede ser suficiente y ahorra CTranslate2/modelo.
3. Evaluar Piper vía sherpa-onnx (Apache-2.0) para eliminar la dependencia GPL de piper1-gpl; misma voz ONNX, distinto runtime.
4. Criterio: latencia de comando ≤1,5 s, RAM ≤300 MB adicional, sin GPU.

### Fase 3 — Conversación y eco

1. Adaptar Endpointer con histéresis, early STT y barge-in de PersonalJarvis.
2. Evaluar SmartTurn (8,7 MB) solo si mejora la detección de fin de turno; no adoptarlo por defecto.
3. Mantener semiduplex hasta integrar AEC real; documentar la limitación.
4. Criterio: interrupción <400 ms, sin auto-transcripción, sin falsos cortes.

### Fase 4 — Seguridad y OpenCode

1. Añadir `RiskTier` (`safe/monitor/ask/block`) a `DesktopAutomation`, con blacklist/whitelist y ledger de auditoría.
2. Verificar ventana en primer plano antes/después de cada acción (target guard).
3. Mejorar el parser NDJSON de OpenCode y el manejo de sesiones/permisos, sin copiar el Agentic IDE.
4. Criterio: ninguna acción sin aprobación; auditoría consultable; tests de rechazo.

### Fase 5 — Memoria y documentación

1. Añadir BM25/log de conversación al `MemoryStore` si mejora la recuperación.
2. Actualizar `THIRD_PARTY_NOTICES.md` con Apache-2.0/NOTICE de PersonalJarvis y archivos adaptados.
3. Documentar instalación, licencias, límites y resultados medidos.
4. Instalador actualizado.

## 8. Riesgos y mitigaciones

| Riesgo | Mitigación |
| --- | --- |
| Vosk español confunde nombres propios | Gramática + free-decode + energía; probar con tu voz y falsos positivos |
| Free-decode añade latencia | Solo se ejecuta tras un candidato de gramática; medir |
| «Jarvis, abre…» en una frase | Usar el resto del free-decode como instrucción; si no, segundo turno |
| Licencia GPL de Piper | Migrar a sherpa-onnx o revisar obligaciones antes de distribuir |
| Apache/NOTICE | Incluir LICENSE/NOTICE, marcar archivos, no usar marca/identidad ajena |
| Upstream grande | No fork; copiar/adaptar módulos pequeños y tests propios |
| Micrófono Sonar silencioso | Activar/enrutar en SteelSeries GG; probar Realtek/EMEET; no es un fallo de STT |
| VLM 9B en 8 GB | Preferir 3B/4B Q4; cargar solo al analizar; descargar tras inactividad |

## 9. Bloqueo actual de la prueba de voz

La prueba real con micrófono no pudo completarse:

- Entrada `SteelSeries Sonar - Microphone` (MME), WASAPI y DirectSound: RMS ≈0,0003, pico ≈–50 dBFS.
- Vosk/Whisper no reciben voz; la primera transcripción fue una alucinación del prompt, ya corregida con una puerta de energía y eliminando el prompt largo en comandos.
- Solución: abrir SteelSeries GG/Sonar, comprobar que el micrófono físico está seleccionado, no silenciado y enrutado a «Microphone»; o elegir `Micrófono (Realtek(R) Audio)`/`EMEET SmartCam S600` en `voice.input_device`.
- Con audio TTS español, Vosk y faster-whisper sí transcriben correctamente; el pipeline de software está listo.

## 10. Fase 1 implementada (2026-12-08)

La Fase 1 se implementó y verificó:

- VAD Silero ONNX directo, sin torch; `torch` y `silero-vad` desinstalados.
- Vosk KWS español con gramática y free-decode; openWakeWord opcional desactivado por defecto.
- Whisper tiny eliminado del camino idle; faster-whisper small se carga bajo demanda tras el wake.
- Piper con carga perezosa.
- Medición: **540 MB / 4,3 % CPU → 274 MB / 1,6 % CPU** en reposo; torch ya no está.
- Vosk: «Jarvis» 186 ms; «Jarvis abre la calculadora» ~289 ms, resto recuperado; negativa sin wake. Si el resto es acústicamente ambiguo, Whisper lazy se usa solo tras el wake.
- `pytest`: **28 passed**.
- Whisper `small` local (483 MB) sustituye a tiny en comandos; la conversación real usa la nueva personalidad JARVIS.
- Prueba real de voz completada: Vosk detectó «JARVIS», Piper preguntó «¿Qué necesitas?» y respondió tras la instrucción.
- Licencias: `LICENSE`, `NOTICE`, `THIRD_PARTY_NOTICES.md` con atribución Apache-2.0/MIT/Vosk.

Sigue pendiente la validación con el micrófono físico (Sonar entrega silencio) y las fases 2-5 (benchmark STT/TTS, AEC, risk tiers, memoria).

## 11. Decisión

Estrategia **B** aprobada e iniciada: mantener JARVIS y adaptar selectivamente PersonalJarvis. No se ha sustituido captura, OCR/UIA, VLM, MCP, Skill, plugin ni dashboard. PersonalJarvis se usa como referencia/adaptación con atribución.
