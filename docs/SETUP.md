# Instalación y operación

## Requisitos

- Windows 11 de 64 bits.
- Python 3.11-3.13 (probado 3.13.15).
- Node.js 24 (para el plugin de OpenCode).
- LM Studio con un modelo VLM (recomendado Qwen2.5-VL/Qwen3-VL GGUF Q4).
- OpenCode Desktop/CLI 2.2.5 o compatible con V2.
- Micrófono y altavoces/auriculares.

## 1. Preparar Python y modelos

```powershell
cd C:\Users\Keine\Desktop\PROYECTOS\JARVIS
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
```

Esto crea `.venv`, instala dependencias, descarga el modelo Vosk español, Silero VAD ONNX, el modelo opcional openWakeWord, la voz Piper `es_ES-davefx-medium`, Whisper `tiny` y `small` local, y ejecuta el diagnóstico. El runtime instala **sin torch**. Whisper `small` ocupa ~483 MB y se carga solo al usar la voz; la primera transcripción tarda 1-2 s en CPU.

Si quieres evitar la descarga de modelos:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1 -SkipModels
.\.venv\Scripts\python.exe -m jarvis setup-models
```

## 2. LM Studio

1. Abre LM Studio y descarga un modelo con visión (por ejemplo Qwen2.5-VL-3B/7B o Qwen3-VL-4B en GGUF Q4).
2. Cárgalo. En un RTX 5060 de 8 GB, usa contexto 4096 y offload ~85 % si el modelo es de 6-7 GB.
3. Arranca el servidor local en el puerto 1234.
4. Comprueba:

```powershell
.\.venv\Scripts\python.exe -m jarvis doctor
```

Debe aparecer `lmstudio.server=true`, `vision_model` y `type=vlm`.

Si no tienes VLM local, JARVIS sigue funcionando con OCR/UIA. Para usar el VLM de OpenCode, activa `cloud_images` en el dashboard con confirmación explícita.

## 3. Micrófono

El dispositivo por defecto de Windows se usa si `voice.input_device=null`. Si tienes varios (SteelSeries Sonar, Realtek, cámara), selecciona uno por índice o por nombre:

```jsonc
"voice": {
  "input_device": "SteelSeries Sonar - Microphone",
  "output_device": "SteelSeries Sonar - Gaming"
}
```

Lista dispositivos:

```powershell
.\.venv\Scripts\python.exe -m jarvis voice-check --devices
```

Prueba de TTS (reproduce audio):

```powershell
.\.venv\Scripts\python.exe -m jarvis voice-check --tts "Hola, soy JARVIS. Estoy listo."
```

Prueba de micrófono y transcripción (pide hablar; no guarda audio):

```powershell
.\.venv\Scripts\python.exe -m jarvis voice-check --record 5
```

La palabra exacta «JARVIS» usa **Vosk KWS** con gramática y free-decode; no requiere entrenamiento. openWakeWord está desactivado por defecto (`voice.openwakeword_enabled=false`) porque Vosk es más fiable para esta palabra y consume menos CPU. Habla claro y a 30-60 cm del micrófono. Si hay mucho ruido, ajusta `voice.wake_min_rms`. Si el micrófono es Sonar y no entrega señal, actívalo/enrútalo en SteelSeries GG o cambia `voice.input_device`.

### Modo Live (conversación de voz en tiempo real)

Con `voice.live.enabled=true`, tras detectar «JARVIS» localmente (Vosk) se abre una
sesión de **audio bidireccional en streaming** contra Gemini Live API (el
equivalente a «Live de ChatGPT» con una clave de Gemini): el micrófono se envía
por WebSocket, el VAD de servidor detecta el fin de turno, la respuesta llega en
fragmentos de audio PCM16 (24 kHz) que se reproducen al instante y el usuario
puede interrumpir (barge-in) hablando por encima. La wake word sigue siendo
local: **no se transmite audio hasta oír «JARVIS»**.

```jsonc
"voice": {
  "live": {
    "enabled": true,
    "provider": "gemini",
    "model": "gemini-3.8-live",      // también gemini-4-live, gemini-2.5-flash-native-audio-latest…
    "voice": "Charon",               // voz masculina grave (Puck, Fenrir, Orus también son masculinas)
    "api_key_env": "GEMINI_API_KEY", // la clave se lee del secretstore (gemini_api_key) o de esta variable
    "vad_enabled": true,             // VAD de servidor (detección automática de actividad)
    "vad_silence_duration_ms": 550,  // fin de turno tras este silencio
    "vad_prefix_padding_ms": 400,
    "vad_start_sensitivity": "START_SENSITIVITY_HIGH",
    "vad_end_sensitivity": "END_SENSITIVITY_HIGH"
  }
}
```

- La clave se guarda en `data/secrets.json` con `secretstore.set_secret("gemini_api_key", "...")` (o se define `GEMINI_API_KEY`); nunca va en `jarvis.json`.
- Para volver al pipeline 100 % local (Vosk → Silero → Whisper → LLM → Piper), pon `voice.live.enabled=false` y reinicia.
- La respuesta de audio se reproduce por `voice.output_device` (en este equipo, «Altavoces (Realtek(R) Audio)»).
- Herramientas del modo Live (function calling): `analizar_pantalla`, `leer_pantalla`, `ventana_activa`, `controlar_escritorio`, `escribir_texto`, `pulsar_teclas`, `hacer_clic`, `mover_raton`, `desplazar`, `lanzar_mision`, `hora_y_fecha`, `buscar_memoria`, `recordar` y `observacion_pantalla`. Con `privacy.allow_desktop_actions=true`, `privacy.require_action_approval=false` y `automation.allow_mouse_movement=true` se ejecutan al momento sin pedir confirmación; `lanzar_mision` corre en segundo plano. La persona, la memoria persistente, el historial reciente y el contexto del escritorio se inyectan en el `systemInstruction` de cada sesión.

## 4. Arrancar

### Sin abrir el dashboard (segundo plano)

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start-background.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\install-autostart.ps1
```

El overlay flotante (MIC/CAP) es el indicador visible y permite silenciar, pausar, abrir el dashboard o detener JARVIS. El servicio arranca oculto. Para quitar el inicio automático, usa `install-autostart.ps1 -Remove`.

### Con dashboard

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

El servicio queda en `127.0.0.1:8765`, con el dashboard en una ventana de Edge. Indicadores visibles:

- micrófono (activo/silenciado);
- captura (activa/pausada);
- wake word;
- visión completa sin redacción de ventanas;
- última instrucción/respuesta;
- modelos, CPU/RAM/VRAM;
- eventos y acciones pendientes.

Parar todo:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\stop.ps1
```

## 5. OpenCode

Abre OpenCode en la carpeta JARVIS. El archivo `.opencode/opencode.jsonc` ya está preparado para este equipo. Comprueba:

```powershell
opencode mcp list       # ✓ jarvis connected
opencode plugin list    # jarvis.desktop
```

En una sesión de OpenCode:

- La Skill `jarvis-desktop` aparece automáticamente y puede cargarse.
- Las herramientas MCP `jarvis_*` están disponibles; en Code Mode aparecen como `tools.jarvis.*`.
- El plugin añade `tools.jarvis.desktop_status`, `tools.jarvis.privacy_status` y el comando `/jarvis-context`, que inyecta un resumen **solo cuando se ejecuta**.

Si mueves el proyecto de carpeta, actualiza las rutas absolutas de `.opencode/opencode.jsonc` o ejecuta `scripts/install-opencode.ps1` para el MCP.

Instalación global del MCP (opcional, hace copia de seguridad):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install-opencode.ps1 -Global
```

Para compilar el plugin tras editar TypeScript:

```powershell
cd opencode-plugin
npm install
npm run build
```

## 6. Diagnóstico y pruebas

```powershell
.\.venv\Scripts\python.exe -m jarvis doctor
.\.venv\Scripts\python.exe -m jarvis capture-test --seconds 4
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m jarvis mcp-test
```

`capture-test` no guarda nada salvo que uses `--save`. No hay redacción de ventanas: se guarda la imagen completa.

## 7. Problemas frecuentes

| Síntoma | Comprobación |
| --- | --- |
| `opencode` no está en PATH | Usa el CLI de `%APPDATA%\ai.opencode.desktop\cli\2.2.5-x64\opencode-cli.exe` |
| LM Studio `server=false` | `lms server start`; recarga el modelo VLM |
| VLM tarda mucho | Es normal en frío; mantén el modelo cargado y baja la captura a 1400 px |
| No detecta «JARVIS» | Prueba `voice-check --record 5`; revisa micrófono y umbral; prueba «hey jarvis» |
| Se activa con la TV | Sube el umbral y usa auriculares; el fallback STT es sensible a «Jarvis» |
| OCR ilegible | Aumenta `vision.ocr_max_width` hasta 2560; evita UI muy pequeña |
| WebSocket reconecta | Ya corregido; si ocurre, revisa consola del dashboard |
| Plugin no carga | `npm install && npm run build`; ruta absoluta en `.opencode/opencode.jsonc` |
| Token inválido | Borra `data\token` con el servicio parado; se regenera |
| Ventana en negro | Ya no debería ocurrir: la redacción de ventanas se eliminó |

## 8. Privacidad

No actives `cloud_images` si no quieres que una captura puntual salga del equipo. No se guarda audio. No hay redacción de ventanas: JARVIS puede ver y analizar toda la pantalla. Revisa [PRIVACY_SECURITY.md](PRIVACY_SECURITY.md).
