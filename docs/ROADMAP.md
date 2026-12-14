# Roadmap

## Hecho (v0.1)

- Captura WGC + DXGI fallback, ring, cambios, keyframes, SQLite.
- OCR nativo es-ES, UIA, ventana activa y metadatos completos.
- VLM local LM Studio + ruta OpenCode opt-in.
- Wake exacto Vosk KWS, VAD Silero ONNX sin torch, STT lazy, TTS lazy, conversación de seguimiento, mute.
- Cerebro local/OpenCode, intenciones locales.
- API, WebSocket, dashboard, controles de privacidad y parada.
- MCP 16 herramientas, Skill, plugin V2, configuración OpenCode.
- 21 tests, documentación y scripts.

## Siguiente

1. **Validación de wake con la voz real**: el micrófono SteelSeries Sonar está mudo; probar con Realtek/EMEET y ajustar `wake_min_rms`. Si se necesita <300 ms, evaluar un modelo openWakeWord personalizado.
2. **AEC real**: integrar cancelación acústica (WebRTC AEC/Speex) para barge-in con eco muy fuerte; `EchoGuard` ya cubre el caso normal.
3. **VLM de UI**: probar Qwen2.5-VL-3B / Qwen3-VL-4B Q4 para bajar VRAM y latencia; evaluación con capturas de diálogos/errores.
4. **Captura dirigida por ventana**: WGC `window_hwnd` para analizar solo una aplicación y evitar fondo.
5. **Instalador completo**: Inno Setup + bootstrap de Python/modelos + accesos directos + tarea de inicio opcional.
6. **Dashboard de configuración**: editor visual de dispositivos, modelos y retención.
7. **Plugin GUI de OpenCode**: panel nativo con estado JARVIS y aprobaciones (API `@opencode/plugin/gui`).
8. **Screenpipe opcional**: adaptador para búsqueda histórica si el usuario ya lo usa; mantener captura nativa como primaria.
9. **Pruebas multi-monitor y DPI**: 2-3 pantallas, escalas distintas, rotación.
10. **Métricas de latencia**: instrumentar captura→OCR→VLM→voz y exponer percentiles.

## No objetivos

- Vigilancia oculta, captura de credenciales, keylogging encubierto.
- Ejecución de shell arbitraria desde MCP.
- Enviar audio o imágenes a la nube por defecto.
- Prometer tasas de fps o latencias no medidas en el equipo.
