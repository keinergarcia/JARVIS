# JARVIS · Windows 11

Asistente de escritorio multimodal, local-first, integrado con **OpenCode V2**. Observa la pantalla, transcribe voz en español, responde con Piper, analiza visualmente con un VLM local y expone su contexto a agentes mediante **MCP**, una **Skill** y un **plugin V2**.

> Estado: primera versión funcional y verificada en el equipo objetivo (RTX 5060 8 GB, Ryzen 7 7700X, Windows 11 Pro). Algunas capacidades dependen de modelos descargados y de la configuración del micrófono. Lee las limitaciones antes de usarlo.

## Lo que ya funciona

- Captura real de todos los monitores con **Windows Graphics Capture** y fallback a **DXGI Desktop Duplication**.
- Búfer circular + detección de cambios + almacenamiento selectivo en SQLite.
- **OCR nativo de Windows** en español, UI Automation y metadatos de ventana.
- VLM local en **LM Studio** (probado con el modelo VLM Qwen 9B del equipo) y VLM alternativo de OpenCode solo con consentimiento.
- Activación local exacta con **Vosk KWS** (gramática + confirmación free-decode, CPU-only, ~45 MB) y **openWakeWord opcional** como vía rápida.
- Transcripción de comandos con **faster-whisper bajo demanda**, TTS local **Piper con carga perezosa**, conversación de seguimiento e interrupción por wake word.
- VAD **Silero ONNX sin torch**; el servicio en reposo ronda **375 MB de RAM y ~4 % de un núcleo** con la captura a 5 fps. La limpieza automática libera LM Studio/Whisper.
- Razonamiento con **DeepSeek vía OpenCode** (probado) o LM Studio.
- **16 herramientas MCP** + **Skill `jarvis-desktop`** + **plugin V2** cargados y probados en OpenCode.
- Dashboard local con vista previa en vivo, estados, métricas, historial, privacidad y aprobación de acciones.
- Acciones de escritorio con **aprobación humana obligatoria** en el dashboard.
- **Autonomía persistente:** misiones con DAG, presupuesto, checkpoints y reanudación tras reinicio; agentes especializados con allowlist de herramientas; memoria híbrida con deduplicación; investigación con citas verificadas en código; aprobaciones por niveles; panel de autonomía en el dashboard. Detalle: [docs/AUTONOMY.md](docs/AUTONOMY.md) · estado: [docs/IMPLEMENTATION_STATUS.md](docs/IMPLEMENTATION_STATUS.md).
- **Computer-use local:** bucle observar → decidir (VLM local) → actuar (con aprobación) → verificar (UIA/OCR/diferencia visual); sin shell ni planes de pago.
- **Memoria con embeddings locales:** opcional en LM Studio; búsqueda híbrida FTS5 + vectores, sin nube.
- **API keys para Gemini/OpenRouter:** panel en el dashboard, guardado local con ACL y prueba real del proveedor; sin claves en el código ni en los logs.
- **Control de ratón en tiempo real:** trayectoria Bézier suave con `SendInput` absoluto, multi-monitor, sin saltos; se detiene si agarras el ratón y se activa desde Privacidad. Los clics siguen pidiendo aprobación. Detalle: [docs/MOUSE.md](docs/MOUSE.md).
- **Sin restricciones de contenido** al hablar, escribir o analizar: no hay listas de temas prohibidos ni autocensura. Las barreras que quedan son de seguridad: aprobación de acciones, consentimiento para la nube y defensa ante inyección de prompts.
- **Visión completa:** no hay redacción de ventanas ni filtros de imagen; JARVIS puede ver y analizar cualquier ventana, incluidas banca, gestores de contraseñas o incógnito.
- **Interfaz HUD animada**: reactor central, anillos, partículas, onda de voz real, navegación lateral y paneles de diagnóstico.
- **Modo «JARVIS hablando»**: al hablar, el reactor ocupa el centro de la pantalla con anillos, halo reactivo al audio y estado de voz, sin mostrar el texto de la respuesta.
- **Visión en directo**: la vista previa usa MJPEG local a 5 fps, sin recapturar si la observación está en pausa.
- **Turnos de voz corregidos**: endpointing de 1200 ms configurable (800–2000), pre-buffer de 400 ms, frases de hasta 45 s y cierre solo tras el silencio confirmado.
- **Barge-in real**: si empiezo a hablar mientras JARVIS responde, aborta el TTS, descarta la generación anterior y me escucha; incluye protección de eco por envolvente.
- **Consumo contenido**: captura a 5 fps (tope duro 5), OCR limitado y limpieza automática de LM Studio/Whisper por inactividad. Detalles: [docs/VOICE_TURNS.md](docs/VOICE_TURNS.md).
- **Control de visión por voz**: «activa/reanuda la visión», «pausa/desactiva la observación» y «¿me ves?» se resuelven sin pasar por el LLM.
- **Micrófono corregido**: la entrada Realtek sustituye a SteelSeries Sonar, que llegaba en silencio; Vosk ya detecta actividad y el wake responde «¿Qué necesita, señor?» sin llamar al modelo.
- **Primer wake limpio**: «JARVIS» solo no se envía al LLM ni arrastra contexto de otra sesión; cada activación desde reposo abre un historial nuevo.
- **Visión OpenCode**: GLM 5.3 Flash, ~5,7–6,0 s en modo conciso; el VLM local queda como alternativa medida (80 s) y no se carga por defecto.
- **Personalidad J.A.R.V.I.S.** en español: formal, preciso, ironía seca, «señor», con voz Piper tratada con EQ/compresión/reverberación sutil.
- 149 pruebas automáticas pasando.

## Skills de diseño visual

OpenCode descubre **25 skills** en `.opencode/skills` (además de la skill operativa `skills/jarvis-desktop`). Son instrucciones de desarrollo, no dependencias del runtime; no se instaló `three`, React ni ninguna librería nueva.

| Área | Skills |
| --- | --- |
| Dirección y diseño | `impeccable`, `frontend-design`, `design-taste-frontend`, `ui-ux-pro-max` |
| Movimiento | `animate`, `review-animations`, `improve-animations`, `find-animation-opportunities`, `choreograph`, `animation-performance`, `animation-vocabulary`, `emil-design-eng`, `motion-design`, `learn-taste` |
| 3D y materiales | `lighting`, `indirect-lighting`, `glass`, `metal`, `material-composition`, `tsl-materials`, `procedural-geometry`, `threejs-director` |
| React y web | `composition-patterns`, `react-best-practices`, `web-design-guidelines` |
| JARVIS | `jarvis-desktop` |

- La skill solicitada como `emil-design` se llama realmente `emil-design-eng` en el repositorio de Emil Kowalski; no se duplicó.
- `review-animations` declara `disable-model-invocation: true`; OpenCode la muestra igualmente, así que se invoca de forma explícita.
- Las skills Three.js son guías para futuros trabajos 3D/WebGPU (Three.js 0.187, TSL). El HUD actual sigue siendo HTML/CSS/Canvas vanilla para mantenerlo ligero.
- Licencias y atribuciones en `THIRD_PARTY_NOTICES.md` y `.opencode/skills/README.md`.

## Modo segundo plano

JARVIS puede quedar escuchando sin abrir el dashboard:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start-background.ps1
```

Aparece un **overlay flotante** arriba a la derecha con los indicadores MIC/CAP:

- doble clic: abre el dashboard;
- clic en MIC: silencia/activa el micrófono;
- clic en CAP: pausa/reanuda la captura;
- clic derecho: menú para abrir dashboard, silenciar, pausar o detener.

Para que arranque solo al iniciar sesión:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install-autostart.ps1
# quitar:
powershell -ExecutionPolicy Bypass -File .\scripts\install-autostart.ps1 -Remove
```

El servicio corre oculto; el overlay es el indicador visible obligatorio de micrófono/captura. Al decir «JARVIS», pregunta «¿Qué necesita, señor?» y queda escuchando.

## Inicio rápido

```powershell
cd C:\Users\Keine\Desktop\PROYECTOS\JARVIS
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

El dashboard se abre en una ventana de Edge. Para detener todo:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\stop.ps1
```

Abre OpenCode en esta misma carpeta. La configuración `.opencode/opencode.jsonc` ya incluye el MCP, la Skill y el plugin. Comprueba:

```powershell
opencode mcp list          # jarvis connected
opencode plugin list       # jarvis.desktop
```

## Modelos

| Componente | Modelo/engine | Dónde |
| --- | --- | --- |
| Visión | Windows Media OCR / UI Automation | Local, nativo |
| VLM local alternativo | `qwen3.8-9b-distill-uncensored-heretic` (VLM, Q4_K_M) | LM Studio; no cargado por defecto |
| Chat local alternativo | `qwen3.8-9b-distill-uncensored-heretic` | Selector «Qwen 3.8 local»; carga LM Studio al elegirlo |
| VLM OpenCode | `opencode-go/glm-5.3-flash` | OpenCode; `vision.vlm_provider=opencode` |
| Wake exacto | Vosk `vosk-model-small-es-0.42` (gramática + free-decode) | `models/vosk` |
| Wake rápido opcional | `hey_jarvis_v0.1` (openWakeWord) | `models/openwakeword` |
| VAD | Silero VAD ONNX (sin torch) | `models/vad` |
| STT | faster-whisper `small` local (483 MB); `tiny` de respaldo | `models/whisper-small` |
| TTS | Piper `es_ES-davefx-medium` | `models/piper` |
| Razonamiento | `opencode/muse-ember-1.1-free` (free por defecto) | OpenCode; selector en dashboard |
| Alternativas de chat | Nemotron Lightning / Iceman / Flint / Seaglass free; MiMo, DeepSeek y GLM baratos | Selector con medición |

El dashboard incluye un selector de **modelo de chat** con modelos free y baratos.
Al aplicar uno, JARVIS ejecuta una prueba real, mide la latencia y guarda el
modelo solo si responde en menos de 20 s; si falla, vuelve al anterior. Los
modelos que fallaron en este CLI aparecen deshabilitados. El valor por defecto es
`opencode/muse-ember-1.1-free`.

Descarga/verifica los modelos locales:

```powershell
.\.venv\Scripts\python.exe -m jarvis setup-models
```

LM Studio: carga un modelo con `type=vlm` (por ejemplo Qwen2.5-VL/Qwen3-VL GGUF Q4). JARVIS lo detecta por `http://127.0.0.1:1234/api/v0/models`. El modelo de 9B probado usa ~6,2 GB de VRAM; no cargues otro modelo grande a la vez.

## Cambiar visión local ↔ nube

Por la regla 2, el valor por defecto es **OpenCode** (`opencode-go/glm-5.3-flash`).
El selector permite elegir `Local` o `Auto`, pero antes de usarlo hay que medir:
la visión local tarda ~80 s y retiene ~7,8 GB de VRAM. No se carga el modelo local
si no se va a usar.

Desde el dashboard, panel **Visión → Proveedor de visión**, puedes elegir `Auto`, `Local` u `OpenCode`. El botón **Cargar local** carga el modelo en LM Studio si no está cargado y lo selecciona; **Descargar local** libera la VRAM y, si la nube está autorizada, vuelve a OpenCode.

También está disponible por API: `GET/PATCH /api/vision`, `POST /api/vision/local/load` y `POST /api/vision/local/unload`.

`vision.vlm_provider` acepta `auto`, `local` u `opencode`:

- `auto`: usa el VLM local si está cargado; si no, usa la nube (con `cloud_images=true`).
- `local`: solo LM Studio.
- `opencode`: solo el modelo de `intelligence.cloud_vision.model`.

Cargar/descargar el modelo local sin tocar la configuración:

```powershell
lms unload qwen3.8-9b-distill-uncensored-heretic
lms load qwen3.8-9b-distill-uncensored-heretic
lms ps
```

Para usar la nube, activa **Imágenes en la nube** en el dashboard (pide confirmación) o pon `privacy.cloud_images=true` y `intelligence.cloud_vision.enabled=true`. Sin ese consentimiento, las capturas no salen del equipo.

La captura tiene un límite duro de 5 fps (`CaptureEngine`), exactamente el valor de `vision.fps`; no se relaja aunque el JSON diga otro valor. El VLM no analiza 30 fotogramas por segundo: el análisis sigue siendo bajo demanda o por muestreo.

## Arquitectura

```
captura WGC/DXGI → búfer circular → detección de cambios
                                      ├→ OCR nativo / UIA
                                      ├→ SQLite (eventos, OCR, keyframes)
                                      └→ VLM local / OpenCode (bajo demanda)
voz: micrófono → VAD ONNX → Vosk KWS (JARVIS) → comando (Vosk resto o Whisper lazy) → cerebro → Piper lazy
OpenCode: MCP jarvis + Skill jarvis-desktop + plugin V2
Dashboard: FastAPI + WebSocket + Edge app
```

Lee [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/RESEARCH.md](docs/RESEARCH.md) y la [auditoría de PersonalJarvis](docs/PERSONALJARVIS_AUDIT.md).

## Privacidad por diseño

- La detección de «JARVIS» es local; no se envía audio continuo a ningún modelo.
- No se guarda audio (la configuración rechaza `save_audio=true`).
- No hay redacción de ventanas ni filtros de imagen: JARVIS puede ver, guardar y analizar toda la pantalla, incluidas ventanas de banca, contraseñas o incógnito.
- `cloud_images=false` por defecto. Si se activa, solo se envían capturas puntuales al VLM de OpenCode.
- Servicio ligado a `127.0.0.1`, token local con ACL de usuario, CSP y protección de Host.
- Acciones de ratón/teclado desactivadas por defecto y aprobación humana obligatoria.
- Sin filtros de contenido en las respuestas: JARVIS puede hablar de cualquier tema. Las barreras que quedan son de seguridad: aprobación de acciones, consentimiento para subir imágenes a la nube y defensa ante inyección de prompts.
- Botón de parada inmediata y retención configurable.

Detalles en [docs/PRIVACY_SECURITY.md](docs/PRIVACY_SECURITY.md) y en la [auditoría de censura](docs/NO_CENSORSHIP_AUDIT.md).

## Herramientas MCP

`jarvis_get_screen_state`, `jarvis_get_latest_frame`, `jarvis_get_monitors`, `jarvis_get_active_window`, `jarvis_get_screen_text`, `jarvis_get_visual_history`, `jarvis_get_recent_events`, `jarvis_analyze_screen`, `jarvis_start_observation`, `jarvis_stop_observation`, `jarvis_get_voice_status`, `jarvis_speak`, `jarvis_listen`, `jarvis_execute_desktop_action`, `jarvis_get_actions`, `jarvis_get_capabilities`, `jarvis_create_mission`, `jarvis_list_missions`, `jarvis_mission_status`, `jarvis_run_mission`, `jarvis_search_memory`, `jarvis_remember`, `jarvis_run_agent`, `jarvis_run_team`, `jarvis_research`, `jarvis_computer_use`, `jarvis_mouse_status`, `jarvis_mouse_move`, `jarvis_get_approvals`, `jarvis_decide_approval`, `jarvis_autonomy_status`.

Referencia completa: [docs/MCP_TOOLS.md](docs/MCP_TOOLS.md).

## Comandos útiles

```powershell
.\.venv\Scripts\python.exe -m jarvis doctor
.\.venv\Scripts\python.exe -m jarvis capture-test --seconds 4
.\.venv\Scripts\python.exe -m jarvis voice-check --devices
.\.venv\Scripts\python.exe -m jarvis voice-check --record 5
.\.venv\Scripts\python.exe -m jarvis voice-check --tts "Hola, soy JARVIS."
.\.venv\Scripts\python.exe -m jarvis missions list
.\.venv\Scripts\python.exe -m jarvis missions create "Investiga el mercado de portátiles" --start
.\.venv\Scripts\python.exe -m jarvis memory search "¿dónde vivo?"
.\.venv\Scripts\python.exe -m jarvis agents list
.\.venv\Scripts\python.exe -m jarvis research run "¿Cómo funciona la fotosíntesis?"
.\.venv\Scripts\python.exe -m jarvis cu "Abre el Bloc de notas y escribe hola"
.\.venv\Scripts\python.exe -m jarvis autonomy
.\.venv\Scripts\python.exe -m pytest -q
```

## Limitaciones honestas

- La palabra exacta «JARVIS» usa Vosk español con gramática: ~0,3 s de decodificación tras el silencio de la frase, CPU-only, sin entrenamiento por usuario. Si el resto de la frase no parece un comando, se recurre a Whisper (carga bajo demanda) para no actuar sobre una transcripción ambigua. openWakeWord queda desactivado por defecto; si se activa, reconoce «hey jarvis» y añade latencia menor pero más CPU.
- Si el micrófono no capta, revisa la entrada en SteelSeries GG o cambia `voice.input_device`; JARVIS mantiene el micrófono abierto durante el TTS para el barge-in.
- La cancelación de eco es un detector de eco por envolvente, no AEC acústico completo: el micrófono permanece abierto mientras JARVIS habla para permitir barge-in. Si hay mucho eco, JARVIS puede tardar unas décimas en distinguirlo; usa auriculares o ajusta `voice.echo_correlation_threshold`.
- El VLM local tarda ~6-30 s según si el modelo está cargado y el tamaño de la captura.
- WGC entrega fotogramas dirigidos por cambios; una pantalla totalmente estática puede producir menos frames. La API puede capturar bajo demanda.
- No hay redacción de ventanas: el VLM puede analizar cualquier contenido visible. La única barrera de imagen es `cloud_images=false` para no subir capturas a la nube.
- El instalador Inno Setup incluido es una base para distribución; requiere Python y LM Studio instalados.

## Pruebas

Resultados reales en [docs/TEST_RESULTS.md](docs/TEST_RESULTS.md):

- OCR español: `4729-GAMMA` leído correctamente en 7-12 ms.
- Captura WGC 2560×1440, 3 fps, 277 frames en una sesión de dashboard.
- VLM local: identificó el dashboard, GPU y paneles en 31 s (incluye carga en frío).
- DeepSeek vía OpenCode: respuesta de voz en 1,38 s.
- MCP + Skill + plugin cargados en OpenCode 2.2.5.
- `pytest`: 149 passed.
- Voz real con `small`: transcripciones coherentes y respuestas con personalidad JARVIS («…sería de mal gusto morder la mano que me da corriente»).
- Prueba real de voz: Vosk detectó «JARVIS», Piper preguntó «¿Qué necesitas?» y respondió tras la instrucción; STT tiny cargado solo bajo demanda.
- Fase 1 de PersonalJarvis: VAD ONNX sin torch + Vosk KWS + retirada de Whisper del wake; 274 MB RSS / 1,6 % CPU en reposo.

## Licencias y atribuciones

JARVIS es Apache-2.0. Incluye adaptaciones de PersonalJarvis (Apache-2.0), el modelo Silero VAD (MIT), Vosk (Apache-2.0) y voces Piper con sus propias licencias. Consulta `LICENSE`, `NOTICE` y `THIRD_PARTY_NOTICES.md`. No hay afiliación con PersonalJarvis ni con Marvel/Disney.

## Estructura

```
jarvis/            runtime, captura, percepción, voz, inteligencia, memoria, automatización
  missions/        misiones persistentes (DAG, checkpoints, presupuesto)
  toolkit/         registro de herramientas, riesgo, aprobaciones y auditoría
  agents/          perfiles, bucle ReAct, especialistas y rutinas
  research/        investigación con verificación de citas
  safety/          tiers, sandbox de rutas y broker de aprobaciones
mcp-server/        servidor MCP stdio (31 herramientas)
opencode-plugin/   plugin V2 compilado (desktop_status, privacy_status, /jarvis-context)
skills/            Skill jarvis-desktop
dashboard/         UI local (Edge app)
config/            configuración validada + JSON Schema
scripts/           setup, start, stop, dashboard, instalación OpenCode
tests/             unitarias e integración
docs/              arquitectura, autonomía, investigación, seguridad, pruebas, roadmap
installer/         base Inno Setup
```

