# Investigación y decisiones técnicas

Fecha de verificación: 2026-12-08.

## Entorno comprobado

| Elemento | Resultado |
| --- | --- |
| Windows | Windows 11 Pro 10.0.26300 |
| CPU | AMD Ryzen 7 7700X |
| GPU | NVIDIA GeForce RTX 5060, 8151 MiB, driver 617.42 |
| RAM | 32 GB DDR5 |
| Node.js | 24.15.0 |
| Python | 3.13.15 |
| .NET SDK | 9.0.305 |
| OpenCode | Desktop + CLI 2.2.5 |
| LM Studio | 2 modelos: VLM Qwen 9B Q4_K_M (6.7 GB) y embedding |
| Audio | SteelSeries Sonar + Realtek; entrada/salida por defecto disponibles |
| Monitores | 1 × 2560×1440 (KG271U) |

## Fuentes principales consultadas

- OpenCode V2, plugins: https://opencode.ai/v2/docs/build/plugins y https://opencode.ai/v2/docs/build/plugins/server
- OpenCode V2, MCP: https://opencode.ai/v2/docs/mcp-servers
- OpenCode V2, Skills: https://opencode.ai/v2/docs/skills
- OpenCode V2, API/cliente: https://opencode.ai/v2/docs/api y https://opencode.ai/v2/docs/build/client
- SDK MCP Python v2: https://py.sdk.modelcontextprotocol.io/v2/
- Windows Graphics Capture: https://learn.microsoft.com/windows/uwp/audio-video-camera/screen-capture
- `windows-capture` (WGC/D3D11 para Python): https://pypi.org/project/windows-capture/ , https://github.com/NiiightmareXD/windows-capture
- DXGI Desktop Duplication: https://learn.microsoft.com/windows/win32/direct3ddxgi/desktop-dup-api
- `dxcam`: https://pypi.org/project/dxcam/
- Windows Media OCR: https://learn.microsoft.com/uwp/api/windows.media.ocr
- openWakeWord: https://github.com/dscripka/openWakeWord ; modelo `hey_jarvis_v0.1` en release v0.5.1
- Silero VAD: https://github.com/snakers4/silero-vad
- faster-whisper: https://github.com/SYSTRAN/faster-whisper
- Piper: https://github.com/rhasspy/piper ; voces https://huggingface.co/rhasspy/piper-voices
- LM Studio REST API: `GET http://127.0.0.1:1234/api/v0/models` (campo `type=vlm`)
- Screenpipe (evaluado): https://github.com/mediar-ai/screenpipe
- WgcSharp (evaluado): https://github.com/shimat/WgcSharp

## Decisiones

### 1. Núcleo en Python, no C#

C#/.NET 9 está disponible y sería razonable para un servicio WGC nativo. Se eligió Python por:

- OCR de Windows, UIA, audio, STT y VLM tienen ecosistema maduro y verificable.
- Menos código de interoperabilidad para prototipar y probar.
- El rendimiento necesario (3 fps, OCR 40 ms) se cubre de sobra; el coste real está en el VLM, no en el lenguaje.

La captura queda aislada en `jarvis/capture/engine.py`. Si se necesita un servicio nativo, se puede sustituir por WgcSharp sin tocar MCP ni dashboard.

### 2. WGC primario, DXGI fallback

`windows-capture` 2.0.1 usa Windows.Graphics.Capture + D3D11 con wheels `cp39-abi3` para Windows. Se comprobó captura 2560×1440 BGRA, 3 fps, 0 errores. `monitor_index` es **1-based** en esa API.

`dxcam` 0.3.0 se mantiene como fallback y para `capture_once` cuando la observación está pausada. DXGI Desktop Duplication está soportado en Windows 11 y la GPU objetivo. WGC es más limpio con ventanas y composición; DXGI es una alternativa real, no simulada.

### 3. OCR nativo + UIA + VLM

Windows Media OCR tiene español (`es-ES`, `es-MX`) instalado. Se midió 7-12 ms para el fixture y ~40 ms para 2560×1440. No requiere modelos externos ni GPU. UIA aporta estructura de controles. El VLM se reserva para errores, diálogos y elementos gráficos.

RapidOCR no se usó: su versión `onnxruntime` declara `<3.13`, incompatible con el Python del equipo. Tesseract no estaba instalado. La OCR nativa es superior en integración y latencia.

### 4. VLM local primero

El modelo existente en LM Studio se anuncia como `type=vlm` y respondió correctamente a una imagen de prueba (leyó `4729-GAMMA`). Se usa vía API OpenAI-compatible con imagen base64 y `/no_think`. El modelo tarda ~6 s en caliente y ~31 s en frío para una pantalla completa.

OpenCode ofrece `opencode/nemotron-3.5-super-vl-free` y `nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b`; se implementó como ruta **opt-in** (`cloud_images=true`). No se envía ninguna imagen sin ese consentimiento.

### 5. STT en CPU, no en GPU

faster-whisper `small`/`tiny` en CPU int8 evita competir por los 8 GB de VRAM con el VLM. La RTX 5060 queda para el VLM y la composición. El wake exacto ya no usa Whisper; Vosk lo sustituye. Whisper `small` se carga solo tras el wake para comandos.

### 6. Wake word: Vosk exacto + openWakeWord opcional

El modelo preentrenado `hey_jarvis_v0.1` está entrenado para «hey jarvis» en inglés. Con TTS español obtuvo puntuaciones ~0,0001-0,026, por debajo del umbral. No puede garantizar «JARVIS» en todas las voces.

Solución implementada (Fase 1, 2026-12-08):

1. **Vosk KWS español** con gramática `["jarvis","[unk]"]` como vía exacta siempre encendida; ~45 MB, CPU, Apache-2.0.
2. **Free-decode** solo cuando la gramática detecta un candidato: confirma y recupera el resto («abre la calculadora»). Si el resto no parece un comando, Whisper lazy re-transcribe el segmento; nunca se carga en idle.
3. VAD **Silero ONNX sin torch** y segmentación con pre-roll de 500 ms para no cortar la primera sílaba.
4. openWakeWord queda **opcional y desactivado por defecto**; solo se carga si `voice.openwakeword_enabled=true`.
5. Puerta de energía (`wake_min_rms`) y rechazo de habla larga no confirmada para reducir falsos positivos.

Medición propia: «Jarvis» → `jarvis` en 186 ms; «Jarvis abre la calculadora» → resto correcto en 289 ms; negativa sin wake; RTF gramática ~0,016. Torch ya no se instala ni se importa. Todo el audio se procesa localmente y no se persiste. La validación con la voz del usuario sigue pendiente por el silencio del micrófono SteelSeries Sonar.

### 7. Piper TTS

`piper-tts` 1.9.0 tiene wheel Windows abi3. La voz `es_ES-davefx-medium` se sintetizó correctamente (2,77 s de audio en 1,5 s). Se reproduce por `sounddevice` con frases progresivas y stop event.

### 8. OpenCode: CLI para razonamiento, MCP para contexto

- El razonamiento de voz usa `opencode-cli.exe run --format json -m opencode-go/deepseek-v4.1-flash`; se midió 1,38 s.
- El contexto del escritorio se expone por MCP; OpenCode lo carga al abrir el proyecto.
- Se comprobó en vivo: `jarvis connected`, skill `jarvis-desktop` disponible, plugin `jarvis.desktop` cargado.
- OpenCode normaliza los nombres MCP como `<servidor>_<herramienta>`; con servidor `jarvis` las herramientas aparecen como `jarvis_jarvis_get_screen_state` (o `tools.jarvis.jarvis_get_screen_state` en Code Mode).

### 9. MCP Python v2

El SDK instalado es `mcp 2.3.0`, donde `FastMCP` se renombró a `MCPServer`. Se usó `from mcp.server import MCPServer`, `@mcp.tool(name=...)`, `Image(data=..., format="jpeg")` y transporte stdio. El listado de 16 herramientas se verificó con `jarvis mcp-test` y con el cliente de OpenCode.

### 10. Plugin V2

`@opencode/plugin` 2.4.6. El plugin usa `Plugin.define`, `ctx.tool.transform`, `ctx.command.transform` y `ctx.session.instructions.entry.put`. Se compiló con TypeScript sin errores y OpenCode lo cargó como `jarvis.desktop`. La ruta `./opencode-plugin` se resolvió respecto a `.opencode/`, por lo que se usa ruta absoluta en la configuración del proyecto.

## Licencias y mantenimiento (revisar antes de distribuir)

| Proyecto | Observación |
| --- | --- |
| OpenCode | Revisar licencia del cliente/desktop y términos del proveedor |
| LM Studio | Aplicación propietaria; uso local gratuito según sus términos |
| PersonalJarvis (adaptado) | Apache-2.0; NOTICE y archivos modificados |
| openWakeWord | Apache-2.0 (verificar release) |
| Vosk + modelo español | Apache-2.0 |
| Silero VAD | MIT (verificar) |
| faster-whisper / CTranslate2 | MIT / Apache-2.0 (verificar) |
| Piper / voces | Piper1-gpl es GPL-3.0; cada voz tiene licencia propia. Revisar antes de empaquetar |
| windows-capture / dxcam | Verificar MIT/BSD en el repositorio |
| Windows OCR / WGC | API del sistema operativo |
| Screenpipe | No se incluye; si se integra, revisar licencia y privacidad |

El instalador no incluye modelos ni credenciales. Las licencias de las voces y modelos deben acompañar cualquier distribución.
