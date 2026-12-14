# Turnos de voz, endpointing e interrupciones

Fecha: 2026-12-08. Este documento describe la auditoría del flujo de voz, la
causa raíz de las respuestas prematuras y los cambios aplicados.

## Causa raíz

1. **Endpointing fijo e ignorado.** `create_segmenter()` creaba el segmentador
   de comandos con `silence_ms=800` y `max_seconds=15` hardcodeados, aunque
   `VoiceConfig` ya tenía `silence_ms` y `max_utterance_seconds`. Una pausa
   natural de 700–900 ms o una frase de más de 15 s se cortaba y se enviaba al
   modelo antes de terminar.
2. **`AudioPlayer.stop()` bloqueado.** `play_pcm()` mantenía `self._lock`
   durante toda la reproducción; `stop()` intentaba adquirir el mismo lock y no
   podía abortar el stream hasta que terminara el audio completo.
3. **Procesamiento en el hilo de audio.** `_handle_segment()` ejecutaba STT y
   `brain.respond()` de forma síncrona dentro del controlador. Mientras el
   modelo pensaba, el micrófono no se procesaba y no se podía interrumpir.
4. **Barge-in limitado a openWakeWord.** Durante `speaking` solo se comprobaba
   openWakeWord; con Vosk (la vía por defecto) o con habla normal no había
   interrupción. El micrófono se ignoraba y el diseño semiduplex evitaba el eco
   a costa de no poder interrumpir.
5. **Evento de parada compartido.** El `threading.Event` de TTS se reutilizaba y
   se limpiaba al iniciar una respuesta nueva; un worker antiguo podía reanudar
   audio obsoleto.

## Flujo corregido

```
IDLE
  └─ wake word «JARVIS» → LISTENING
       └─ VAD + 1200 ms de silencio → PROCESSING (hilo aparte)
            └─ respuesta → SPEAKING (Piper)
                 ├─ fin de TTS → LISTENING/FOLLOW_UP → IDLE
                 └─ voz del usuario → INTERRUPTED → LISTENING → PROCESSING…
```

- El controlador de audio nunca ejecuta STT ni el modelo.
- Cada turno tiene una **generación** monotónica. Si el usuario interrumpe, la
  generación cambia y cualquier respuesta/STT/TTS antiguo se descarta.
- El TTS usa un `Event` nuevo por respuesta y `AudioPlayer.stop()` aborta el
  stream sin esperar al lock.
- El micrófono permanece abierto durante `SPEAKING` para detectar barge-in.
- Si la transcripción es solo «JARVIS», no se envía al modelo: se mantiene
  `LISTENING` y se ignora el turno vacío. Esto evita respuestas raras al primer
  wake.
- Cada activación desde `IDLE` fija un `history_since`; el prompt solo recibe
  turnos de los últimos 10 minutos y posteriores a esa activación. La memoria
  persistente no se borra, solo no se reinyecta.
- Al interrumpir se cancela el proceso de OpenCode en curso (`Popen` +
  `cancel_event`) y se descarta cualquier resultado de una generación anterior.

## Parámetros finales

| Parámetro | Valor | Rango | Uso |
| --- | ---: | ---: | --- |
| `voice.silence_ms` | 1200 | 800–2000 | Silencio para cerrar turno |
| `voice.pre_roll_ms` | 400 | 100–1000 | Audio previo al inicio de voz |
| `voice.vad_threshold` | 0.5 | 0.2–0.9 | Sensibilidad Silero (comandos) |
| `voice.min_speech_ms` | 220 | 80–1000 | Descarta ruidos muy cortos |
| `voice.max_utterance_seconds` | 45 | 5–120 | Frases largas sin corte forzado |
| `voice.barge_in` | true | — | Interrupción por voz |
| `voice.barge_in_min_speech_ms` | 280 | 100–1000 | Evita barge-in por un clic/ruido |
| `voice.barge_in_threshold` | 0.62 | 0.3–0.95 | Silero más estricto durante TTS |
| `voice.echo_guard` | true | — | Protección contra autoactivación |
| `voice.echo_correlation_threshold` | 0.55 | 0.1–0.99 | Correlación de envolvente |
| `voice.echo_energy_ratio` | 1.8 | 1.0–10.0 | Voz del usuario más fuerte que el eco |

## Protección de eco

No se implementó AEC acústico completo. `jarvis/voice/echo.py` compara la
envolvente de energía del PCM que se está reproduciendo con la envolvente del
micrófono, buscando retardos de hasta 500 ms. Si la correlación es alta y el
micrófono no es claramente más fuerte que la reproducción, el frame se trata
como eco y se descarta para barge-in. Si el usuario habla por encima, la
correlación baja o la energía sube y se permite la interrupción. Esto mantiene
el micrófono activo sin que JARVIS se active con su propia voz.

Para una cancelación de eco completa haría falta una referencia WASAPI loopback
y un filtro adaptativo (NLMS); queda como mejora futura. La solución actual es
ligera y suficiente para el equipo objetivo.

## Semántica de fin de turno

Se evaluó un detector semántico. La arquitectura actual transcribe **después**
de cerrar el turno con Silero, por lo que un detector semántico requeriría STT
parcial en streaming y un modelo adicional. No se añadió para no duplicar el
flujo ni cargar otro modelo. El cierre sigue siendo acústico, con 1200 ms
configurables y protección de pausas naturales.

## Pruebas

`pytest`: **71 passed**.

Cobertura nueva en `tests/test_voice_turns.py`:

- pausa de 700 ms dentro de una frase → un solo turno;
- silencio real de 1500 ms → dos turnos;
- frase de 20 s → no se corta a los 15 s;
- barge-in durante SPEAKING → INTERRUPTED/LISTENING, STT y respuesta nueva;
- eco detectado → no interrumpe;
- «JARVIS» solo durante barge-in → sigue escuchando sin respuesta vacía;
- generación obsoleta → no arranca TTS;
- `AudioPlayer.stop()` retorna en <250 ms aunque el stream esté escribiendo;
- VAD real + Piper: pausa de 700 ms y cierre a 1200 ms;
- mantenimiento descarga el VLM inactivo.

## Micrófono

La entrada por defecto `SteelSeries Sonar - Microphone` entregaba RMS 0,0008
(silencio). Se midieron todas las entradas y se fijó
`voice.input_device="Micrófono (Realtek(R) Audio)"`, con RMS 0,012–0,013 en
reposo. Tras reiniciar, `audio_level` subió a 0,186 y Vosk detectó actividad.
Si el micrófono vuelve a silenciarse, revisa SteelSeries GG o cambia
`voice.input_device`.

## Consumo

La captura tiene un límite duro de 5 fps (`CaptureEngine`), exactamente el valor
de `vision.fps`. El OCR se limita a uno cada 6 s y se omite
cuando la ventana activa es el propio HUD. LM Studio se descarga a los 180 s sin
analizar y Whisper a los 300 s sin transcribir. En la medición final el proceso
JARVIS quedó en ~34 % de un núcleo (~4 % de 8), RAM 42–46 % y VRAM 14–29 %;
Windows Defender/Edge/OpenCode pueden sumar al porcentaje global del HUD.

## Archivos modificados

- `jarvis/config.py`: endpointing, barge-in, eco y `MaintenanceConfig`.
- `jarvis/intelligence/brain.py`: cancelación del proceso de OpenCode por turno.
- `jarvis/capture/engine.py`: tope duro de 5 fps.
- `jarvis/perception/vlm.py`: carga bajo demanda de LM Studio tras la limpieza.
- `jarvis/voice/vad.py`: segmentador configurable, `speech_ms`, modo barge.
- `jarvis/voice/audio.py`: parada no bloqueante y referencia de eco.
- `jarvis/voice/echo.py`: nuevo detector de eco por envolvente.
- `jarvis/voice/manager.py`: estados, generaciones, hilos, barge-in, cancelación.
- `jarvis/voice/stt.py`: marca de último uso y descarga por inactividad.
- `jarvis/service/runtime.py`: mantenimiento, OCR limitado, auto-limpieza.
- `jarvis/service/app.py`: `/api/voice/stop`, `/api/maintenance*`.
- `dashboard/app.js`, `dashboard/index.html`, `dashboard/styles.css`: estados
  nuevos, núcleo sin texto, sin transcripción de respuestas y botón de limpieza.
- `config/jarvis.json`, `config/jarvis.example.json`, `config/jarvis.voice-test.json`.
- `tests/test_voice_turns.py`: 12 pruebas de endpointing, barge-in, eco,
  cancelación y VAD real.

