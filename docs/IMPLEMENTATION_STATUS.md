# Estado de implementación

Actualizado: 2026-12-09.

## Implementado en esta fase

| Área | Estado | Entrada |
|---|---|---|
| Misiones persistentes con DAG, presupuesto, checkpoints, reintentos y reanudación | Completo | `jarvis/missions/`, `/api/missions`, `jarvis missions` |
| Registro de herramientas con JSON Schema, tiers y auditoría | Completo | `jarvis/toolkit/`, `/api/tools` |
| Aprobaciones humanas durables (timeout = deny) | Completo | `jarvis/safety/approvals.py`, `/api/approvals` |
| Sandbox de rutas y lista negra | Completo | `jarvis/safety/paths.py`, `jarvis/safety/risk.py` |
| Agentes especializados con allowlist, techo de permisos y bucle ReAct | Completo | `jarvis/agents/`, `/api/agents` |
| Rutinas programadas por agente | Completo | `jarvis/agents/scheduler.py`, `/api/routines` |
| Memoria de hechos con deduplicación, supersesión y consolidación | Completo | `jarvis/memory/semantic.py` |
| Episodios de conversación y extracción conservadora de perfil | Completo | `jarvis/memory/extract.py`, `voice/manager.py` |
| Retrieval híbrido FTS5/BM25 + embeddings opcionales | Completo | `SemanticMemory.search()` |
| Investigación con lectura de fuentes y verificación de citas | Completo | `jarvis/research/`, `/api/research` |
| Gateway de modelos con routing, cooldown, latencia y coste | Completo | `jarvis/intelligence/gateway.py`, `/api/models/gateway` |
| Presupuesto de VRAM y carga/descarga LM Studio | Completo | `jarvis/runtime/residency.py`, `/api/models/residency` |
| Integración API, CLI y MCP | Completo | `jarvis/service/app.py`, `jarvis/cli.py`, `mcp-server/server.py` |
| Panel de autonomía en el dashboard | Completo | `dashboard/index.html`, `app.js`, `styles.css`; probado a 1440/1024/390 |
| Routing por tarea en el turno de voz | Completo | `VoiceBrain.gateway` en `jarvis/intelligence/brain.py` |
| Equipos de agentes secuenciales con síntesis del coordinador | Completo | `jarvis/agents/team.py`, `/api/teams/run` |
| Computer-use local perceive-act-verify | Completo | `jarvis/cu/`, `/api/cu/run`, `jarvis cu` |
| Embeddings locales opcionales | Completo | `jarvis/memory/embeddings.py`, `memory.embedding_model` |
| API keys Gemini/OpenRouter desde dashboard | Completo | `jarvis/secretstore.py`, `/api/providers`, panel `API de modelos` |
| Cualquier API de IA con detección por prefijo | Completo | `jarvis/providers.py`, `/api/providers/detect`, `/api/providers/custom` |
| Botón «Activar voz» si el runtime arrancó con voz off | Completo | `/api/voice/enable`, `dashboard/app.js` |
| Control de ratón suave en tiempo real | Completo | `jarvis/mouse.py`, `/api/mouse/*`, `mouse_move` |
| Pruebas | 149 pasando | `tests/test_mouse.py`, `test_providers.py`, `test_gateway.py`, `test_secretstore.py`, `test_cu.py`, `test_embeddings.py`, `test_missions.py`, `test_toolkit.py`, `test_agents.py`, `test_team.py`, `test_research.py`, `test_api_autonomy.py`, `test_voice_enable.py` |

## Pendiente / siguiente fase

| Área | Por qué falta | Prioridad |
|---|---|---|
| Mensajería agente-agente libre y reuniones | Equipos secuenciales con síntesis ya existen; falta un bus de conversación multi-ronda | Media |
| Aprendizaje de skills desde resultados | La memoria guarda episodios; no se promueven a skill automáticamente | Media |
| Integraciones de pago (Claude Code / Codex) | Descartadas por decisión del usuario; todo lo nuevo funciona con LM Studio/Ollama/local | — |
| AEC acústico completo | Hoy hay echo guard por envolvente, no AEC de hardware | Media |
| UI de resolución de citas/evidencias | El informe ya marca exactas/parciales/no encontradas | Baja |

## Invariantes que no se deben romper

1. El modelo no confirma sus propias acciones destructivas.
2. Toda acción de escritura pasa por `SafetyPolicy` + aprobación o allowlist explícita.
3. Las rutas se resuelven antes de comprobar el sandbox.
4. Las misiones escriben cada transición; un reinicio no pierde el trabajo.
5. Las citas se comprueban contra la página guardada, no contra el criterio del modelo.
6. La memoria no guarda preguntas, rumores ni datos de terceros como si fueran del usuario.
7. En 8 GB de VRAM no se mantienen a la vez LLM y VLM grandes; el residency manager debe liberar antes de cargar.
