# Autonomía persistente

Esta capa convierte a JARVIS de un asistente reactivo en un sistema con
misiones, herramientas tipadas, agentes especializados, memoria duradera y
aprobaciones humanas. Todo vive en el mismo SQLite (`data/jarvis.db`) y se puede
usar desde la API, el CLI o MCP.

## Módulos

| Módulo | Responsabilidad |
|---|---|
| `jarvis/missions/` | Misiones persistentes: modelos, store SQLite, planner y motor de ejecución. |
| `jarvis/toolkit/` | Registro de herramientas con JSON Schema, tiers de riesgo, aprobaciones y auditoría. |
| `jarvis/agents/` | Perfiles de agente, bucle ReAct acotado, especialistas y rutinas programadas. |
| `jarvis/memory/semantic.py` | Memoria híbrida: hechos, episodios, FTS5/BM25 y embeddings opcionales. |
| `jarvis/research/` | Investigación profunda con extracción y verificación de citas en código. |
| `jarvis/intelligence/gateway.py` | Gateway de modelos: OpenAI-compatible/Ollama, routing por tarea, salud, cooldown, latencia y coste. |
| `jarvis/runtime/residency.py` | Presupuesto de VRAM y control de qué modelo LM Studio está cargado. |
| `jarvis/safety/` | Riesgo (`safe`/`monitor`/`ask`/`block`), sandbox de rutas y broker de aprobaciones. |

## Misión persistente

Una misión es un objetivo con un DAG de tareas, un presupuesto y un checkpoint.
El motor ejecuta **una tarea lista a la vez**, escribe cada transición y reanuda
tras un reinicio.

```
proposed -> approved -> queued -> running -> completed
                                   |  \-> blocked -> queued (resume)
                                   |  \-> failed  -> queued (resume)
                                   \-> paused -> queued
```

- **Dependencias:** una tarea solo es ejecutable cuando todas sus dependencias
  están `completed`.
- **Reintentos:** hasta `max_retries` por tarea; luego la misión queda `blocked`
  con el error real.
- **Presupuesto:** `max_steps`, `max_seconds`, `max_retries`, `max_tasks`.
  Al agotarse, la misión se bloquea; no se pierde el trabajo hecho.
- **Checkpoint:** después de cada tarea se guardan los resultados y se permite
  `{{result:<key>}}` en los argumentos de tareas posteriores.
- **Recuperación:** al arrancar, `running` vuelve a `queued` y las tareas
  `running` a `ready`.
- **Aprobación:** una misión nace `proposed`; `approve` la habilita y `start` la
  pone en cola. Nada destructivo se ejecuta sin pasar por el gate de riesgo.

### Planificador

`plan_goal()` reconoce investigación, pantalla, archivos, memoria y sistema; el
resto se convierte en `recuperar contexto -> razonar -> guardar resultado`.
`plan_with_llm()` acepta un plan JSON del cerebro, pero valida cada herramienta
contra el registro y cae al plan determinista si el JSON es inválido.

## Herramientas y permisos

Cada herramienta declara:

```python
ToolSpec(
    name="write_file",
    description="...",
    parameters={...},
    handler=_write_file,
    risk=RiskTier.ASK,
    category="files",
    required=("path", "content"),
)
```

El registro aplica, en este orden:

1. allowlist del agente (`allowed_tools`);
2. validación de parámetros;
3. lista negra (bloquea siempre);
4. lista blanca (degrada a `safe`);
5. tier declarado;
6. aprobación humana si el tier es `ask`;
7. ejecución con timeout;
8. auditoría en `tool_runs` y evento.

Herramientas incluidas: hora, sistema, archivos (sandbox), memoria, misiones,
ventanas, observación de pantalla, `fetch_url` con protección SSRF y `research`.
`run_shell` **no se registra por defecto**; existe `register_shell_tool()` para
una build explícita de alto riesgo y su tier es `block`.

## Agentes

Cada agente tiene instrucciones, allowlist de tools, presupuesto, ámbito de
memoria y, opcionalmente, rutinas. El bucle es acotado:

```
mensajes -> cerebro -> {"tool": ..., "args": ...} -> registro -> resultado
                    \-> {"final": "..."} -> fin
```

Especialistas sembrados: `Jarvis` (coordinador), `Researcher`, `Coder`,
`Vision`, `Automator`, `Memory`, `Critic`. Se pueden crear o desactivar desde la
API/CLI. Las rutinas aceptan `every_seconds` o `at_time` (`HH:MM`) y marcan su
siguiente ejecución antes de lanzar el agente, evitando duplicados.

### Equipos de agentes

`TeamRunner` ejecuta un equipo acotado y secuencial: cada especialista recibe el
objetivo y las aportaciones anteriores; el coordinador sintetiza al final. No
hay chat libre ni recursión: cada miembro tiene su allowlist, presupuesto y
memoria. Por defecto usa `Researcher` + `Critic`; se puede elegir con
`members`.

```powershell
jarvis agents team "Compara tres portátiles y dime cuál conviene"
jarvis agents team "Revisa este error" --members Researcher Critic
```

API: `POST /api/teams/run` con `{"goal": "...", "members": ["Researcher"]}`.

## Memoria híbrida

- `mem_facts`: un hecho activo por `(scope, key)`; un valor nuevo supersede al
  anterior en lugar de sobrescribirlo.
- Deduplicación por valor normalizado y similitud; consolidación bajo demanda.
- `mem_episodes`: resúmenes de conversaciones/tareas.
- FTS5/BM25 para recuperación léxica; embeddings opcionales para recuperación
  semántica. La puntuación combina semántica, léxica, recencia e importancia.
- Ámbitos: `user`, `agent:<id>`, proyectos. Un agente no ve la memoria privada
  de otro salvo que se le conceda.

## Investigación verificable

`ResearchRunner` hace `PLAN -> INVESTIGATE -> WRITE -> VERIFY`:

1. divide la pregunta en subpreguntas;
2. busca y **abre** cada página;
3. extrae una cita y la comprueba contra el texto guardado (`exact`/`partial`/
   `missing`);
4. ensambla el informe con fuentes y citas;
5. renumera citas; una cita que apunta a nada se convierte en `[?]`.

No se acepta un snippet como evidencia. El informe indica cuántas citas son
exactas, parciales o no encontradas.

## API

| Método | Ruta | Uso |
|---|---|---|
| GET | `/api/autonomy` | Resumen de misiones, agentes, memoria, tools y aprobaciones. |
| GET/POST | `/api/missions` | Listar / crear misión. |
| GET | `/api/missions/{id}` | Estado, tareas, eventos y siguiente acción. |
| POST | `/api/missions/{id}/approve` | Aprobar una misión propuesta. |
| POST | `/api/missions/{id}/start` | Poner en cola. |
| POST | `/api/missions/{id}/run` | Ejecutar en segundo plano. |
| POST | `/api/missions/{id}/pause` | Pausar. |
| POST | `/api/missions/{id}/resume` | Reanudar y reintentar tareas fallidas. |
| POST | `/api/missions/{id}/cancel` | Cancelar. |
| GET | `/api/missions/{id}/next` | Siguiente tarea ejecutable, sin ejecutarla. |
| GET/POST | `/api/agents` | Listar / crear agentes. |
| POST | `/api/agents/{id}/run` | Ejecutar agente. |
| GET | `/api/agents/{id}/runs` | Historial de ejecuciones. |
| GET/POST | `/api/memory/facts` | Perfil / guardar hecho. |
| POST | `/api/memory/search` | Búsqueda híbrida. |
| DELETE | `/api/memory/facts/{id}` | Olvidar un hecho. |
| POST | `/api/memory/consolidate` | Fusionar duplicados y expirar ruido. |
| GET | `/api/approvals` | Pendientes y recientes. |
| POST | `/api/approvals/{id}/approve|deny` | Decidir. |
| GET | `/api/tools` | Catálogo y auditoría. |
| POST | `/api/research` | Investigación verificable. |
| GET/POST | `/api/routines` | Listar / crear rutinas. |
| GET/POST | `/api/cu` | Historial / ejecutar computer-use local. |
| GET | `/api/memory/embeddings` | Probar embeddings locales. |
| GET | `/api/teams` | Historial de equipos. |
| POST | `/api/teams/run` | Equipo secuencial + síntesis del coordinador. |
| GET | `/api/models/gateway` | Salud, cooldown y coste de los proveedores. |
| GET | `/api/models/residency` | VRAM usada, modelos cargados y aviso de presupuesto. |
| POST | `/api/models/residency/ensure` | Cargar un modelo (descarga el anterior si hace falta). |
| POST | `/api/models/residency/release` | Descargar los modelos LM Studio. |

Todas las rutas requieren `X-JARVIS-Token` (salvo salud/dashboard).

## CLI

```bash
jarvis missions list
jarvis missions create "Investiga el mercado de portátiles" --start
jarvis missions show <id>
jarvis missions run <id>
jarvis missions next <id>

jarvis agents list
jarvis agents run <agent_id> "Resume este proyecto"

jarvis memory remember ciudad Madrid
jarvis memory search "¿dónde vivo?"
jarvis memory profile
jarvis memory consolidate

jarvis tools list
jarvis research run "¿Cómo funciona la fotosíntesis?"
jarvis autonomy
```

## Gateway y residencia de modelos

`ModelGateway` habla OpenAI-compatible (LM Studio, llama.cpp, vLLM, APIs) y
Ollama nativo. Elige proveedor por tarea (`vision`, `code`, `router`, `deep`),
salta los que están en cooldown y registra latencia/tokens/coste en
`model_calls`. `VoiceBrain` sigue siendo el camino de OpenCode; el gateway se
usa para LM Studio/OpenAI-compatible y para las misiones/agentes.

`ResidencyManager` responde a la pregunta de 8 GB: qué hay cargado, cuánto ocupa
y cuánto queda. `POST /api/models/residency/ensure` descarga el modelo actual
antes de cargar otro; `release` libera LM Studio. No adivina tamaños: si el
proveedor no los reporta, los marca como desconocidos.

## Computer-use local

`jarvis/cu/` implementa el bucle que faltaba:

```
observar (screenshot + UIA + OCR)
   -> decidir (VLM local, JSON de una acción)
   -> actuar (DesktopAutomation: allowlist + aprobación)
   -> verificar (texto en UIA/OCR, ventana activa o diferencia visual)
   -> repetir / done / blocked
```

- Máximo 6 pasos y 180 s por defecto.
- Solo acciones de la allowlist: click, type_text, send_keys, scroll,
  focus_window, open_app, open_url, click_text. **No hay shell.**
- Cada acción pasa por la aprobación existente; el bucle no la salta.
- Si no hay progreso verificable tras los reintentos, termina `blocked` con el
  motivo, sin fingir éxito.
- Usa el VLM local (`provider="local"`); si no está disponible, falla con un
  error explícito en lugar de enviar la captura a la nube.

API: `POST /api/cu/run` con `{"goal": "...", "max_steps": 6}`.
CLI: `jarvis cu "Abre el Bloc de notas y escribe hola"`.
MCP: `jarvis_computer_use`.

## Ratón en tiempo real

`jarvis/mouse.py` mueve el cursor con `SendInput` absoluto sobre el escritorio
virtual, no con `SetCursorPos`. La trayectoria es una Bézier con easing, 60–120
Hz, multi-monitor y sin aceleración del puntero. Se activa en **Privacidad →
Control de ratón** y se detiene solo si el usuario agarra el ratón. Los clics
siguen pasando por la aprobación existente. Detalle técnico y límites:
[`docs/MOUSE.md`](MOUSE.md).

API:

```http
GET  /api/mouse/status
POST /api/mouse/enable  {"enabled": true, "confirm": true}
POST /api/mouse/move    {"x": 400, "y": 300, "duration": 0.35}
POST /api/mouse/stop
```

## Embeddings locales

`jarvis/memory/embeddings.py` usa un modelo de embeddings de LM Studio
(OpenAI-compatible) y lo pasa a `SemanticMemory`. Sin modelo configurado, la
memoria sigue funcionando con FTS5/BM25; no hay nube ni dependencia nueva.

```json
"memory": {
  "embedding_model": "text-embedding-nomic-embed-text-v1.5",
  "embedding_base_url": "http://127.0.0.1:1234/v1"
}
```

`GET /api/memory/embeddings` comprueba el modelo y devuelve dimensiones y
latencia. La búsqueda combina semántica, léxica, recencia e importancia.

## Proveedores externos y API keys

El panel **Añadir API de IA** del dashboard acepta cualquier clave y reconoce
el proveedor por su formato:

| Prefijo / pista | Proveedor | URL por defecto |
|---|---|---|
| `AIza...` | Google Gemini | `https://generativelanguage.googleapis.com/v1beta/openai` |
| `sk-proj-...` / `sk-...` | OpenAI | `https://api.openai.com/v1` |
| `sk-or-...` | OpenRouter | `https://openrouter.ai/api/v1` |
| `sk-ant-...` | Anthropic Claude | `https://api.anthropic.com` |
| `gsk_...` | Groq | `https://api.groq.com/openai/v1` |
| `xai-...` | xAI Grok | `https://api.x.ai/v1` |
| `nvapi-...` | NVIDIA NIM | `https://integrate.api.nvidia.com/v1` |
| `hf_...` | HuggingFace | `https://router.huggingface.co/v1` |
| URL local | Ollama / LM Studio / vLLM | la que indiques |

Flujo:

1. Pega la key.
2. Pulsa **Detectar**: rellena nombre, URL y modelo.
3. Corrige la URL/modelo si tu endpoint es distinto.
4. **Guardar y usar**.
5. En la lista, **Probar** hace una llamada real y **Eliminar** borra la key.

La clave se guarda en `data/secrets.json` con ACL de usuario; la API solo
devuelve una versión enmascarada. Los proveedores personalizados se guardan en
`data/providers.json`, sin la clave.

```http
POST /api/providers/detect
POST /api/providers/custom
POST /api/providers/custom/{id}/test
POST /api/providers/custom/{id}/use
DELETE /api/providers/custom/{id}
GET  /api/providers
```

Se soportan los protocolos **OpenAI-compatible**, **Anthropic nativo** y
**Ollama**. No se necesita ninguna suscripción: si la API es gratuita o local,
funciona igual.

## Configuración sin pagos

Todo lo nuevo funciona con LM Studio/Ollama y modelos locales:

```json
{
  "intelligence": {
    "provider": "lmstudio",
    "lmstudio": {
      "enabled": true,
      "base_url": "http://127.0.0.1:1234/v1",
      "model": "qwen3.8-9b-distill-uncensored-heretic"
    }
  },
  "vision": {"vlm_provider": "local"},
  "privacy": {"cloud_images": false},
  "memory": {
    "embedding_model": "text-embedding-nomic-embed-text-v1.5",
    "embedding_base_url": "http://127.0.0.1:1234/v1"
  }
}
```

Con `provider: "auto"` el gateway intenta primero LM Studio y solo cae a
OpenCode si está configurado. No se necesita Claude Code, Codex ni ninguna
suscripción.

## Invariantes de seguridad

- El modelo nunca confirma su propia acción destructiva: la aprobación la emite
  la UI/CLI/MCP, no el prompt.
- Las rutas se resuelven y se comprueban contra raíces permitidas; `.ssh`,
  `.env`, credenciales y directorios del sistema están bloqueados.
- `fetch_url` rechaza esquemas no http(s), hosts locales y direcciones
  privadas/reservadas, y revalida cada redirección.
- Los agentes no pueden usar tools fuera de su allowlist ni crear misiones
  recursivamente sin pasar por el motor.
- Toda ejecución queda en `tool_runs`; toda transición de misión queda en
  `mission_events`.

## Presupuesto de VRAM

Esta capa no carga modelos adicionales. El cerebro de misiones/agentes usa el
proveedor ya configurado (OpenCode, LM Studio u OpenAI-compatible). En un equipo
de 8 GB se recomienda:

- 4B Q4 para router/ack, 8B Q4 bajo demanda;
- Whisper en CPU para voz continua; GPU solo para dictado largo;
- VLM local solo durante una tarea de visión, descargando el LLM si hace falta;
- `fetch_url`/research no consumen VRAM.

## Pruebas

`tests/test_missions.py`, `tests/test_safety.py`, `tests/test_toolkit.py`,
`tests/test_agents.py`, `tests/test_semantic_memory.py`,
`tests/test_research.py` y `tests/test_api_autonomy.py` cubren el ciclo de vida,
persistencia, reintentos, presupuesto, recuperación, sandbox, aprobaciones,
deduplicación y verificación de citas.
