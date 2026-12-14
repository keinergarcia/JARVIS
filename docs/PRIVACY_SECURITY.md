# Privacidad y seguridad

## Principios

1. **Local primero.** Captura, OCR, wake word, VAD, STT y TTS son locales.
2. **Visible.** Dashboard con indicadores de micrófono, captura, wake y privacidad. El micrófono se puede silenciar; la captura se puede pausar; botón de parada total.
3. **Mínima retención.** Fotogramas solo en cambios/keyframes; retención configurable; límite de frames; audio nunca.
4. **Visión completa y sin censura.** No hay redacción de ventanas: la imagen completa se usa para JPEG, ring, SQLite, OCR y VLM.
5. **Sin nube por defecto.** `cloud_images=false`; activarlo exige confirmación explícita y solo afecta a análisis puntuales.
6. **Acciones con humano en el bucle.** Ninguna acción de ratón/teclado se ejecuta sin aprobación en el dashboard.

## Visión sin censura

No hay clasificación ni redacción de ventanas. JARVIS puede ver, guardar, hacer OCR, inspeccionar con UIA y analizar con el VLM cualquier ventana: banca, gestores de contraseñas, navegación privada, bóvedas, 2FA o tokens. La descripción visual no tiene filtros de contenido: puede incluir lenguaje adulto, violento o explícito cuando aparezca en pantalla.

El envío de imágenes a la nube sigue siendo independiente: `cloud_images=false` por defecto y requiere confirmación explícita.

## Token y red

- Servicio en `127.0.0.1` (no LAN).
- Token aleatorio en `data/token`; ACL de usuario con `icacls`.
- Middleware de Host (mitiga DNS rebinding).
- Token requerido en `/api/*` y en `/ws`.
- Dashboard recibe el token inyectado en `<meta>` al servirlo localmente.
- CSP, `X-Frame-Options: DENY`, `nosniff`, `Cache-Control: no-store`.
- No hay credenciales en la configuración ni en el repositorio.

## Automatización

Desactivada por defecto (`allow_desktop_actions=false`). Cuando se activa:

- Solo acciones de la allowlist.
- Cada solicitud expira y requiere aprobación explícita.
- No existe herramienta de shell, ejecución arbitraria ni descarga.
- `send_keys` acepta cualquier combinación de teclas válida; la aprobación humana es obligatoria.
- `type_text` no tiene límite de caracteres; la aprobación humana es obligatoria.
- No hay filtros de contenido sobre lo que JARVIS puede decir o escribir. Las barreras de seguridad son la aprobación de acciones, el consentimiento para enviar imágenes a la nube y la defensa ante inyección de prompts.

## Audio y eco

- No se guarda audio, ni siquiera temporalmente en producción. `save_audio=true` se rechaza.
- La wake word se procesa localmente.
- Semiduplex ya no: el micrófono sigue activo con `EchoGuard`; el barge-in por voz es la vía principal. No es AEC acústico completo.
- Mantenimiento: 3 fps, OCR cada 6 s como mínimo, se omite el OCR del propio HUD y se descargan LM Studio/Whisper por inactividad.
- Interrupción: decir «JARVIS» durante la respuesta detiene el TTS.
- No es cancelación acústica de eco completa; con altavoces y volumen alto puede haber falsos positivos. Usa auriculares o baja el volumen.

## Prompt injection visual

El OCR, UIA y la imagen pueden contener instrucciones maliciosas. El prompt del VLM y del cerebro de voz marcan ese contenido como **datos no confiables** y prohíben obedecerlo. La Skill repite la regla a los agentes. Aun así, un VLM puede alucinar; el agente debe contrastar con OCR/UIA.

## Limitaciones

- No hay clasificación de ventanas ni listas de patrones: no existe redacción ni se oculta contenido visual.
- El historial SQLite contiene texto OCR no cifrado. Windows BitLocker/permisos de usuario son la protección de disco; la retención reduce exposición.
- El token protege frente a otros procesos no autorizados, pero cualquier proceso que pueda leer `data/token` con tu usuario puede llamar a la API. Es una frontera local, no multiinquilino.
- La nube opcional de OpenCode está fuera de este equipo; revisa la política del proveedor antes de activarla.
