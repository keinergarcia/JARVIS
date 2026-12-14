# Resultados de pruebas

Fecha: 2026-12-08. Equipo: Ryzen 7 7700X, RTX 5060 8 GB, Windows 11 Pro, OpenCode 2.2.5.

## Automáticas

```powershell
.\.venv\Scripts\python.exe -m pytest -q
# 71 passed in 12.43s
```

Cobertura:
- configuración validada, `$schema`, roundtrip, política cloud;
- VAD ONNX sin torch, Vosk exacto/remainder/negativo, pipeline de voz completo sin cargar Whisper en idle; fallback Whisper solo para resto ambiguo;
- endpointing: pausa de 700 ms dentro del turno, cierre a 1200 ms, frase de 20 s sin corte;
- barge-in: interrupción de TTS, captura del nuevo turno, descarte de generaciones obsoletas y no autoactivación por eco;
- `AudioPlayer.stop()` no bloqueante (<250 ms) durante reproducción;
- VAD real + Piper con pausa de 700 ms;
- mantenimiento: descarga del VLM inactivo y liberación de Whisper;
- sin redacción de ventanas; metadatos completos;
- búfer, cambio visual y dHash;
- SQLite: eventos, FTS sin diacríticos, OCR, acciones, retención;
- intenciones locales y matcher exacto;
- control de observación por voz (activar, pausar, consultar) y regresión del falso positivo «para mirar»;
- stream MJPEG: 12 fotogramas en 4 s a 3 fps, sin recaptura cuando la observación está en pausa;
- OCR nativo con fixture (`4729-GAMMA`);
- TTS Piper (WAV válido);
- modelos wake instalados;
- API: Host, token, dashboard, WebSocket, privacidad;
- 16 herramientas MCP registradas.

## Captura

- WGC (`windows-capture` 2.0.1) en 2560×1440, 3 fps, 277 frames, 0 errores en una sesión de dashboard.
- Sin redacción de ventanas: la imagen completa se usa para JPEG, ring, SQLite, OCR y VLM.
- La función de redacción fue eliminada; no hay filtros de imagen ni clasificación de ventanas.
- Fallback DXGI implementado y probado en `capture_once`; no se midió fps DXGI sostenido.

## Interfaz

- Verificado en 1440×900, 1024×768, 768×1024 y 390×844 sin desbordamiento horizontal.
- Vista previa MJPEG en directo: 1600×900, clase `preview-frame live`, 0 errores de consola.
- Modo «JARVIS hablando» verificado visualmente en 1440×900, 768×1024 y 390×844: reactor central, anillos y halo de audio, sin texto de respuesta.
- Núcleo sin texto: se eliminaron `J`, `JARVIS` y `EN ESPERA` del interior del reactor.
- Sin transcripción de lo que dice JARVIS en el HUD; el texto completo sigue en la base de datos local.

## Consumo

- Línea base antes de la corrección: CPU 28,8 %, RAM 68,1 %, VRAM 95,8 %, captura a 30 fps por una configuración accidental.
- Tras fijar 5 fps (tope 5) + OCR limitado + limpieza de LM Studio: CPU del proceso JARVIS ~34 % de un núcleo (~4 % de 8), RAM 42–47 %, VRAM 18–29 %. El HUD puede mostrar 15–25 % de CPU del sistema porque incluye Windows Defender, Edge, OpenCode y DWM; no son del servicio.
- `llama-server` pasa de ~6,1 GB de RAM/VRAM retenidos a 0.
- `lms ps`: «No models are currently loaded» tras `POST /api/maintenance/cleanup`.
- El VLM se recarga bajo demanda en ~5 s y vuelve a descargarse tras 180 s sin uso.

## OCR

Fixture de 900×420:

- `JARVIS VLM TEST`
- `Codigo secreto: 4729-GAMMA`
- `VENTANA DE PRUEBA`

Latencia: 7,4 ms (módulo) y 12,4 ms (prueba inicial). Idioma `es-ES`. En pantalla 2560×1440 con dashboard: ~36-40 ms. La precisión en UI pequeña mejora al usar la imagen completa (cambio aplicado tras la prueba).

## VLM local

- LM Studio, `qwen3.8-9b-distill-uncensored-heretic` (type VLM, Q4_K_M, 6,24 GiB).
- Fixture: leyó exactamente `4729-GAMMA`; 6,4 s en caliente.
- Dashboard real vía MCP: identificó «JARVIS · Control Center», GPU RTX 5060, paneles de estado, vista previa y conversación; 31 s en frío (incluye carga).
- VRAM observada: 7,7 GB usados de 8,1 GB con el modelo cargado; conviene no cargar otro modelo grande.

## VLM de OpenCode

- Modelo por defecto: `opencode-go/glm-5.3-flash`; `vision.vlm_provider=opencode`.
- Con `max_width=1024`: **5,94 s, 5,66 s y 5,72 s**. Con `max_width=900` la última medición fue **5,70 s**. Texto coherente, sin errores y por debajo de 10 s.
- El prompt conciso recorta OCR a 1500 caracteres y UIA a 900 para no inflar la petición.
- `cloud_images=true` estaba autorizado explícitamente; no se cambió durante la auditoría.

## Cambio de proveedor y modelo

- Selector de chat en el dashboard: prueba el modelo antes de guardarlo y revierte si falla o tarda más de 30 s.
- **Opción local** `lmstudio/qwen3.8-9b-distill-uncensored-heretic`: el selector carga LM Studio si hace falta, prueba el modelo y cambia `intelligence.provider` a `lmstudio`; al volver a un modelo OpenCode lo descarga. Probado: cambio local **200** en 3,45 s (modelo ya cargado), respuesta «operativo»; vuelta a free y VRAM de 95 % a 20,1 %.
- Default free: `opencode/muse-ember-1.1-free`; prueba de personalidad **4,32 s**.
- Free alternativos verificados: Nemotron Lightning (`2,37 s` técnico, `7,85 s` con personalidad), Iceman, Flint 40B y Seaglass.
- Baratos verificados: MiMo-V2.6-Flash (`7,36 s` con personalidad), DeepSeek V4.1 Flash (`3,35 s` de chat) y GLM-5.3-Flash (`2,95 s` técnico).
- Muse Spark 1.3 Contributor y los free MiMo/DeepSeek devolvieron error en el CLI; quedan visibles pero deshabilitados.
- Chat local temporal (`lmstudio` + Qwen 3.8): **11,74 s**; funciona, pero no es el valor por defecto.
- Visión local temporal (`provider=local`, modelo ya cargado): **80,19 s**; funciona, pero no se usa por defecto por la regla 2.
- El modelo local se descargó de LM Studio al terminar; VRAM volvió de ~7,8 GB a ~1,1 GB.

## Voz y Fase 1 de ligereza

- **Antes:** 540 MB RSS / 4,3 % CPU en reposo; torch 513,7 MB instalado; Silero VAD vía paquete `silero-vad`; Whisper tiny precargado para el wake.
- **Después:** **274 MB RSS / 1,6 % CPU** en reposo; torch eliminado; VAD Silero ONNX directo; Vosk KWS para la palabra exacta; Piper y Whisper cargados bajo demanda.
- Vosk español + gramática: «Jarvis» → `jarvis` (186 ms); «Jarvis abre la calculadora» → gramática `jarvis`, resto Vosk `abre la calculadora` o variante acústica; «Hola, ¿cómo estás?» → sin wake. RTF de gramática ~0,016; free-decode solo tras candidato. Si el resto no es un comando reconocible, Whisper lazy se usa solo entonces.
- VAD ONNX: probabilidad máxima 0,999 en voz y media <0,2 en silencio; sin importar torch.
- Máquina de estados (audio inyectado, sin micrófono): wake Vosk → «abre la calculadora» → respuesta fake → `speaking/follow_up`; **Whisper no se carga en el camino idle** (`loaded_models=[]`).
- Piper: voz `es_ES-davefx-medium`, carga perezosa; síntesis WAV verificada.
- openWakeWord: opcional y desactivado por defecto; con TTS español daba puntuaciones bajas (0,0001-0,026), por eso Vosk es la vía exacta.
- **Micrófono:** la entrada por defecto `SteelSeries Sonar - Microphone` entregaba RMS 0,0008 (silencio). Se midieron las entradas y se fijó `voice.input_device="Micrófono (Realtek(R) Audio)"` (RMS 0,012–0,013 en reposo). Tras reiniciar, `audio_level` subió a 0,186 y Vosk detectó actividad.
- **Primer wake:** «JARVIS» solo ya no se envía al modelo. Se detectó `voice.wake`, se reprodujo el saludo y `last_instruction`/`last_response` quedaron vacíos, sin contexto de copyright ni respuestas de proyectos anteriores. Cada activación desde `idle` abre un historial nuevo de 10 minutos.
- **Prueba real con micrófono (SteelSeries Sonar + entrada Realtek):** Vosk detectó «JARVIS» (RMS 0,055; 229 ms), Piper reprodujo «¿Qué necesita, señor?» y el estado pasó a escucha. Con Whisper `small` local, una instrucción completa se transcribió de forma coherente y JARVIS respondió por voz con personalidad propia (ironía seca, «señor»). Para frases de una sola vez, «JARVIS, ¿qué hora es?» usa el resto de Vosk sin cargar Whisper.
- **Whisper small local:** 483 MB en disco, carga desde `models/whisper-small` sin red y transcribe 1-2 s en CPU int8. Pruebas: «Jarvis abre la calculadora» → «JARVIS abre la calculadora»; frase larga del reactor transcrita con un error menor («gide» por «gire»).
- **Interfaz:** nuevo HUD con reactor CSS, anillos, partículas, onda de audio real, navegación, overlay y paneles; sin errores de consola propios. Captura de verificación en 1600×1500.
- **Personalidad:** prueba vía OpenCode DeepSeek: «Soy J.A.R.V.I.S., su mayordomo digital: sirvo con precisión, ironía medida y la firme promesa de no ejecutar nada sin su permiso, señor.» La respuesta en conversación real mantuvo ese tono.
- Interrupción/eco: barge-in con `EchoGuard` por envolvente; AEC acústico completo pendiente.

## OpenCode + MCP

- `opencode mcp list` → `✓ jarvis connected`.
- Skill `jarvis-desktop` disponible en la sesión.
- Plugin `jarvis.desktop` cargado; herramientas Code Mode `tools.jarvis.desktop_status` y `tools.jarvis.privacy_status` verificadas.
- Llamadas reales desde OpenCode:
  - `jarvis_get_screen_state` → estado, ventana, OCR y eventos.
  - `jarvis_get_screen_text` → OCR es-ES.
  - `jarvis_analyze_screen` → texto del VLM local.
  - `jarvis_execute_desktop_action` con acciones desactivadas → rechazo seguro.
  - `desktop_status` → JSON del estado y privacidad.
- DeepSeek `opencode-go/deepseek-v4.1-flash`: respuesta breve en 1,38 s.

## Dashboard

- Servido en `127.0.0.1:8765`, abierto como app de Edge.
- WebSocket: snapshot inicial correcto. Se detectó una reconexión excesiva por cancelación de `__anext__`; corregida con una tarea persistente y espera sin cancelar.
- Vista previa y token inyectado verificados.

## Pendiente de validación

1. Micrófono físico: validado con Sonar + Realtek (nivel 42 % en Sonar). Si Sonar vuelve a silenciarse, revisar la entrada en SteelSeries GG o usar `voice.input_device`.
2. Barge-in real con altavoces/auriculares.
3. Instalador Inno Setup compilado e instalación limpia en otra cuenta.
4. Prueba de múltiples monitores (el equipo tiene uno).
5. Latencia de VLM con modelo 3B/4B optimizado para UI.

