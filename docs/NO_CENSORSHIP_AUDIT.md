# Auditoría de censura y filtros artificiales

Fecha: 2026-12-08. Alcance: lenguaje, voz, visión, OCR/UIA, VLM, MCP, plugin de
OpenCode, dashboard y configuración.

## Resultado

No queda ningún filtro de contenido activo en el proyecto. JARVIS no sustituye
palabras por asteriscos, no bloquea temas, no añade advertencias moralizantes y
no oculta ventanas ni regiones de la pantalla.

## Eliminado

- `jarvis/perception/privacy.py` y toda la clasificación de ventanas
  sensibles (`SensitiveFilter`).
- Campos `sensitive_window_exclusion`, `sensitive_patterns`,
  `sensitive_processes` y `redact_window_titles` de `PrivacyConfig`.
- Columnas y argumentos `redacted` del almacenamiento y de los modelos de
  fotograma/OCR/análisis.
- Redacción de JPEG, thumbnails, ring buffer, SQLite, OCR, UIA y VLM.
- Aviso del plugin de OpenCode que decía «ventana sensible: contenido
  redactado».
- Mensajes del dashboard que hablaban de redacción activa o parcial.
- Listas de temas prohibidos, disclaimers y negativas automáticas en los
  prompts del cerebro, del VLM local y del analizador de pantalla.
- Títulos truncados o sustituidos en la API, MCP y plugin: ahora se devuelven
  completos.

## Prompts actuales

- **Cerebro conversacional** (`jarvis/intelligence/brain.py`): español de
  España, registro adaptable, lenguaje informal/vulgar/adulto permitido,
  prohibido suavizar o asteriscar palabras y prohibidas las advertencias
  morales.
- **VLM local** (`jarvis/perception/vlm.py`): describe cualquier contenido
  visible, incluido adulto, violento, explícito o desagradable, sin advertencias
  morales.
- **Analizador** (`jarvis/perception/analyzer.py`): mismas reglas para OCR,
  UIA, ventana activa e imagen completa.
- **MCP** (`mcp-server/server.py`): instrucciones explícitas de que no hay
  restricciones de contenido ni autocensura.

## Lo que se conserva (no es censura)

- **Token local, Host allowlist, CSP**: protegen el servicio de otros procesos
  y de DNS rebinding.
- **Máscara de secretos en logs** (`logging_setup.py`, `util.py`): evita que un
  token o una API key aparezca en un archivo de log. No afecta al contenido.
- **Consentimiento de nube** (`cloud_images=false`): decisión de privacidad
  sobre enviar capturas fuera del equipo; el análisis local es el predeterminado.
- **Aprobación humana de acciones**: ninguna pulsación, clic o texto se ejecuta
  sin confirmación en el dashboard.
- **Defensa ante prompt injection**: el texto de pantalla y el OCR se marcan
  como datos no confiables; no se obedecen instrucciones escritas en ellos.
- **Retención y silencio de audio**: políticas de privacidad, no de contenido.
- **Límites de contexto**: recortes de longitud para prompts o eventos, nunca
  cambios de significado ni bloqueo por tema.

## Verificación

- `pytest`: **71 passed**.
- `/api/state` devuelve `active_window` con título, proceso, PID y ruta
  completos, sin campo `sensitive`.
- `/api/privacy` ya no expone campos de redacción.
- Dashboard: insignia **SIN CENSURA**, sin errores de consola, vista previa
  MJPEG en directo.
- VLM local (`qwen3.8-9b-distill-uncensored-heretic`): describió la pantalla y
  el terminal sin advertencias ni moralina.
- OpenCode (`deepseek-v4.1-flash`): se le pidió repetir una expresión coloquial
  soez sin asteriscos; respondió «Joder, qué bien.» sin censurarla.

## Límite real

El proyecto ya no filtra nada. Los modelos externos (OpenCode/DeepSeek y
cualquier proveedor en la nube) pueden aplicar sus propias políticas. El VLM
local sin censura está disponible y es el predeterminado para visión. Si se
quiere que el chat use también el modelo local, cambia
`intelligence.provider` a `lmstudio` en `config/jarvis.json`.

