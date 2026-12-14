# Herramientas MCP

Servidor: `jarvis` (stdio). Implementación: `mcp-server/server.py`, SDK `mcp 2.3.0` (`MCPServer`).

OpenCode normaliza los nombres como `<servidor>_<herramienta>`; con servidor `jarvis` pueden aparecer como `jarvis_jarvis_get_screen_state` o en Code Mode `tools.jarvis.jarvis_get_screen_state`. El nombre canónico del servidor MCP es el de la tabla.

| Herramienta | Parámetros | Devuelve | Seguridad |
| --- | --- | --- | --- |
| `jarvis_get_screen_state` | `include_events=20` | JSON: monitores, ventana activa, observación, OCR, UIA, eventos, privacidad, modelos | Solo lectura. Visión completa por defecto |
| `jarvis_get_latest_frame` | `monitor?`, `fresh=false` | `ImageContent` JPEG completo | Requiere modelo con visión |
| `jarvis_get_monitors` | — | lista de monitores | Solo lectura |
| `jarvis_get_active_window` | — | ventana, proceso, PID | Título y proceso completos |
| `jarvis_get_screen_text` | `monitor?`, `fresh=true` | OCR es-ES + líneas | Lee cualquier ventana |
| `jarvis_get_visual_history` | `query?`, `limit=20`, `since_seconds?` | eventos + OCR históricos | Sin imágenes |
| `jarvis_get_recent_events` | `limit=30`, `since_seconds?` | eventos | Sin imágenes |
| `jarvis_analyze_screen` | `question?`, `monitor?`, `provider=auto` | análisis textual VLM + frame id | Local por defecto; nube solo consentida |
| `jarvis_start_observation` | — | estado de captura | Cambia la observación global |
| `jarvis_stop_observation` | — | estado de captura | Conserva memoria |
| `jarvis_get_voice_status` | — | micrófono, wake, VAD, STT, TTS, última conversación | Solo lectura |
| `jarvis_speak` | `text`, `wait=false` | resultado TTS local | No activa micrófono |
| `jarvis_listen` | `timeout_s=20` | transcripción local | Abre micrófono; indicador visible |
| `jarvis_execute_desktop_action` | `action`, `params_json`, `wait_for_approval=true` | solicitud/aprobación/resultado | Requiere aprobación humana |
| `jarvis_get_actions` | — | acciones pendientes | Solo lectura |
| `jarvis_get_capabilities` | — | estado de componentes | Solo lectura |
| `jarvis_create_mission` | `goal`, `title?`, `start=false` | misión creada y estado | Aprobación/cola |
| `jarvis_list_missions` | `status?` | misiones y progreso | Solo lectura |
| `jarvis_mission_status` | `mission_id` | tareas, eventos, siguiente acción | Solo lectura |
| `jarvis_run_mission` | `mission_id` | ejecución en segundo plano | Reanuda/ejecuta |
| `jarvis_search_memory` | `query`, `scope?` | hechos y episodios | Solo lectura |
| `jarvis_remember` | `key`, `value`, `scope=user` | hecho guardado | Escritura durable |
| `jarvis_run_agent` | `agent_id`, `prompt` | resultado del agente | Allowlist + presupuesto |
| `jarvis_run_team` | `goal`, `members?` | contribuciones + síntesis | Equipo acotado |
| `jarvis_computer_use` | `goal`, `max_steps=6` | pasos + verificación | VLM local + aprobación por acción |
| `jarvis_mouse_status` | — | posición, límites, activado | Solo lectura |
| `jarvis_mouse_move` | `x`, `y`, `duration=0.35` | movimiento suave | Requiere activar control de ratón |
| `jarvis_research` | `question` | informe con citas verificadas | Abre fuentes públicas |
| `jarvis_get_approvals` | — | pendientes y recientes | Solo lectura |
| `jarvis_decide_approval` | `approval_id`, `approved` | decisión | Humano/MCP |
| `jarvis_autonomy_status` | — | resumen de autonomía | Solo lectura |

Recursos:
- `jarvis://screen/state`
- `jarvis://privacy/status`

## Ejemplos

### Estado

```json
{"observation":{"active":true,"capture":{"running":true,"backend_requested":"auto"}},
 "active_window":{"title":"JARVIS · Control Center","process":"msedge.exe"},
 "ocr_latest":{"text":"JARVIS está observando…","language":"es-ES"},
 "privacy":{"cloud_images":false}}
```

### Análisis

Llamada:

```json
{"question":"¿Qué error aparece en esta ventana?","provider":"auto"}
```

Respuesta real del VLM local (2026-12-08):

> «La pantalla muestra la interfaz de “JARVIS · Control Center”… El panel principal… indica que JARVIS está observando…»

### Acción

```json
{"action":"focus_window","params_json":"{\"title\":\"Bloc de notas\"}","wait_for_approval":true}
```

Flujo: se crea una solicitud `pending` → el dashboard muestra Aprobar/Denegar → si se aprueba, se ejecuta y se devuelve el resultado. Si el usuario no responde en `action_timeout_seconds`, expira. Si `allow_desktop_actions=false`, se rechaza de inmediato.

## Integración con OpenCode

Configuración del proyecto:

```jsonc
{
  "mcp": {
    "servers": {
      "jarvis": {
        "type": "local",
        "command": ["C:\\...\\JARVIS\\.venv\\Scripts\\python.exe", "C:\\...\\JARVIS\\mcp-server\\server.py"],
        "cwd": "C:\\...\\JARVIS",
        "codemode": false,
        "timeout": {"execution": 240000}
      }
    }
  },
  "skills": ["./skills"]
}
```

Verificación:

```powershell
opencode mcp list      # ✓ jarvis connected
opencode plugin list   # jarvis.desktop
```
