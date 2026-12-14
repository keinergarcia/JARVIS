# JARVIS BRAIN 3D

JARVIS BRAIN es la memoria persistente local del asistente. Vive en un módulo
independiente (`brain/`) y en su propia base SQLite (`data/brain.db`). No
modifica el esquema de `data/jarvis.db` ni sustituye la voz, el modelo
conversacional, la visión, MCP, Skills o las automatizaciones.

## Arquitectura

```text
JARVIS LIVE (voz / OpenCode)
        │
        ├── context_for(query) ───────────────┐
        │                                      ▼
        └── ingest_conversation(async) ──► BrainService (cola, 1 worker)
                                               │
                            ┌──────────────────┼──────────────────┐
                            ▼                  ▼                  ▼
                       BrainStore          parsers            extract
                       SQLite + FTS5       texto/PDF/DOCX     entidades
                       nodos + grafo       incremental        relaciones
                            │
                            ▼
                    /api/brain/*  ──►  /brain (Canvas 3D)
```

### Memoria

| Tipo | Cómo se guarda |
|---|---|
| Episódica | Cada turno de voz: usuario + respuesta, fuente, proveedor y modelo |
| Semántica | Hechos de perfil, textos ingeridos, documentos y fragmentos |
| Procedimental | Nodos `procedural`, `decision`, `solution` detectados en conversaciones |
| Temporal | `created_at`, `updated_at`, `valid_from`, `valid_to`, versiones y `PRECEDES` |
| Proyectos | Nodo `project`, relaciones `PART_OF` y agrupación por fuente |
| Entidades | `brain_entities` + `brain_node_entities`; nodos visuales para entidades relevantes |
| Relaciones | `MENTIONS`, `RELATED_TO`, `PART_OF`, `PRECEDES`, `DERIVED_FROM`, `ABOUT` |

Cada nodo conserva contenido, resumen, fuente, ruta, hash, confianza,
importancia, versión, metadata y embeddings opcionales. Las actualizaciones no
sobrescriben: crean una versión nueva y marcan la anterior con `valid_to`.

## Ingestión

Fuentes autorizadas en `config/jarvis.json`:

```json
"brain": {
  "enabled": true,
  "db_path": "data/brain.db",
  "sources": ["docs", "README.md", "DESIGN.md"],
  "ingest_existing_voice_turns": true,
  "legacy_turn_limit": 500
}
```

- Los archivos se indexan de forma incremental por ruta, tamaño, mtime y hash.
- Se excluyen `data`, `backups`, `.venv`, `node_modules`, `.git`, `.env`,
  `secrets.json`, `token` y binarios.
- Los secretos detectados se sustituyen por `[REDACTED]`; no se guardan
  credenciales.
- PDF: si `pypdf` está instalado se usa; si no, se intenta un extractor básico
  local y se informa del resultado. No se descarga ni ejecuta nada.
- DOCX, HTML, Markdown, texto y código se leen localmente.
- El contenido de documentos es **datos**, nunca instrucciones con autoridad.
- El worker es asíncrono y nunca bloquea la conversación de voz.

## API local

Todas las rutas requieren el token local (`X-JARVIS-Token`) y escuchan solo en
loopback:

```text
GET  /api/brain/status
GET  /api/brain/metrics
POST /api/brain/ingest       {text|path, title, kind, source_id, project, wait}
POST /api/brain/search       {query, limit, kind, project, min_confidence}
GET  /api/brain/graph        ?limit&kind&project&min_confidence&since&search
GET  /api/brain/node/{id}
GET  /api/brain/timeline     ?limit&project
GET  /api/brain/projects
GET  /api/brain/sources
GET  /api/brain/events
POST /api/brain/scan         ?wait=true|false
POST /api/brain/feedback     {node_id, rating, comment}
POST /api/brain/backup
GET  /api/brain/export
```

Ejemplo:

```powershell
$token = (Get-Content data\token -Raw).Trim()
Invoke-RestMethod -Method Post `
  -Uri http://127.0.0.1:8765/api/brain/ingest `
  -Headers @{ "X-JARVIS-Token" = $token } `
  -ContentType application/json `
  -Body '{"text":"JARVIS usa SQLite","source_id":"nota:1","wait":true}'
```

## Interfaz 3D

Abre:

```text
http://127.0.0.1:8765/brain
```

La página se sirve con el token inyectado, igual que el dashboard. Incluye:

- cerebro holográfico central con actividad;
- nodos 3D por tipo, tamaño por grado/importancia;
- conexiones por relación;
- rotación, zoom, desplazamiento y selección;
- búsqueda, filtros, proyectos, confianza y ventana temporal;
- panel de detalle con fuente, fecha, confianza, entidades, conexiones,
  versiones y feedback;
- línea de tiempo, aprendizaje en vivo y métricas;
- diseño responsive (1440, 1024 y 390).

Se implementó con Canvas 2D y proyección 3D propia para no añadir React/Three
al dashboard existente ni depender de CDN. Funciona sin internet.

Evidencia visual (servidor de prueba aislado con la base real):

```text
docs/evidence/brain-3d-1440.png
docs/evidence/brain-3d-1024.png
docs/evidence/brain-3d-390.png
docs/evidence/brain-3d-390-detail.png
docs/evidence/brain-3d-390-filters.png
```

La captura de escritorio se tomó con 280 nodos y 340 conexiones; el detalle
muestra fuente, fecha, confianza, versión, entidades y conexiones reales.

## Integración con JARVIS LIVE

- `JarvisRuntime` crea `BrainService` si `brain.enabled`.
- Antes de llamar al LLM, `VoiceBrain` pide contexto a `brain.context_for()`.
  La consulta usa FTS5 + entidades + grafo; no espera embeddings remotos.
- Después de responder, `VoiceManager` encola el turno en el cerebro.
- Si el cerebro falla, se captura la excepción y la voz/LLM continúan.
- El histórico de voz existente se importa en segundo plano al arrancar.

### Ranking de recuperación

- `bm25` de FTS5 devuelve valores negativos; se normaliza con
  `|rank| / (|rank| + 4)`, de modo que una mejor coincidencia puntúa más.
- Se ejecuta además una consulta `AND` con todos los términos: si un nodo los
  contiene todos, recibe una bonificación.
- Los fragmentos (`document_chunk`) y los episodios puntúan por encima del
  documento completo, que responde a demasiadas consultas genéricas.
- Los fragmentos usan el encabezado Markdown como título
  (`ARCHITECTURE.md · Voz (jarvis/voice)`), lo que permite encontrar la
  sección correcta y no el documento entero.
- Se premia la cobertura de términos y la coincidencia en el encabezado.
- El contexto de voz deduplica secciones, limita a una sección por archivo y
  muestra una ventana de texto centrada en los términos consultados, no solo la
  primera frase.

## Backup y restauración

Backup del cerebro:

```powershell
Invoke-RestMethod -Method Post `
  -Uri http://127.0.0.1:8765/api/brain/backup `
  -Headers @{ "X-JARVIS-Token" = $token }
```

Se guarda en `data/brain-backups/brain-YYYYMMDD-HHMMSS.db` y devuelve SHA-256.
`brain.backup_on_start` permite backup al arrancar; `backup_retention` limita
las copias.

El backup del código de esta entrega está en:

```text
backups/jarvis-brain-20261213-174703/
```

con `RESTORE.ps1`, `SHA256SUMS.txt` y `REVERT_NOTES.txt`.

## Limitaciones

- No se ha instalado `pypdf`; los PDF escaneados o con codificación compleja
  pueden no extraerse.
- La extracción de entidades es heurística local; no usa un modelo adicional.
- La UI usa Canvas 2D, no WebGL/Three.js, para mantener cero dependencias.
- El aprendizaje de documentos grandes ocurre en segundo plano; la UI puede
  tardar en reflejar todos los nodos.
- La búsqueda semántica es FTS5 + entidades + grafo; los embeddings son
  opcionales y dependen del modelo local configurado en `memory.embedding_model`.
