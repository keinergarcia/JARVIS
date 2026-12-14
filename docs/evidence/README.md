# Evidencia visual — panel de autonomía

Fecha: 2026-12-09. Servidor local en `127.0.0.1:8799` con captura y voz
desactivadas para la prueba.

| Vista | Archivo | Viewport | Resultado |
|---|---|---|---|
| Escritorio | `autonomy-1440-final.png` | 1440×900 | Panel visible, misión en cola, 0 aprobaciones |
| Tablet | `autonomy-1024-final.png` | 1024×768 | Una columna, sin overflow (`scrollWidth 1019`) |
| Móvil | `autonomy-390-final.png` | 390×844 | Una columna, sin overflow (`scrollWidth 385`) |

Comprobaciones funcionales:

- Crear misión desde el formulario del panel → `POST /api/missions` → misión
  creada y ejecutada.
- Una misión con `write_file` queda en `pending` de aprobación; el panel la
  muestra y el botón **Aprobar** la ejecuta; el archivo aparece en
  `data/workspace/`.
- Consola del navegador: **0 errores, 0 warnings** en la carga final.
- Las misiones de prueba se eliminaron al terminar.

Los tres archivos son capturas de página completa con `scale: "css"`.

> Nota: `autonomy-1440-final.png`, `autonomy-1024-final.png` y
> `autonomy-390-final.png` se tomaron en el servidor de pruebas `8799`, que se
> arrancó con la voz desactivada a propósito. No es el servicio normal.
> `voice-enabled-1440.png` se conserva solo en local: contiene títulos de
> ventanas personales y no se publica en el repositorio.

## JARVIS BRAIN 3D

Fecha: 2026-12-13. Servidor local aislado en `127.0.0.1:8777`, con visión y voz
desactivadas para la prueba. El cerebro apunta a la base real `data/brain.db`
(1.677 nodos activos, 13.286 conexiones; el grafo carga 280 nodos y 340
conexiones).

| Vista | Archivo | Viewport | Resultado |
|---|---|---|---|
| Escritorio | `brain-3d-1440.png` | 1440×900 | Cerebro, paneles, detalle, línea de tiempo y métricas |
| Tablet | `brain-3d-1024.png` | 1024×768 | Grafo escalado al espacio libre entre paneles |
| Móvil | `brain-3d-390.png` | 390×844 | Grafo limpio; filtros y detalle bajo demanda |
| Móvil · detalle | `brain-3d-390-detail.png` | 390×844 | Recuerdo, fuente, fecha, confianza, entidades y conexiones |
| Móvil · filtros | `brain-3d-390-filters.png` | 390×844 | Búsqueda, tipos, proyectos y ventana temporal |

Comprobaciones funcionales:

- El grafo consume `/api/brain/graph` con el token local inyectado en la página.
- Seleccionar un nodo abre su detalle real: fuente, fecha, confianza, versión,
  entidades y conexiones.
- Búsqueda y filtros llaman a `/api/brain/graph?search=…&kind=…&project=…`.
- La captura final se tomó con **0 errores de consola**.
- La base `data/brain.db` conserva 1.677 nodos activos y el índice FTS
  sincronizado (0 huérfanos) tras la verificación.

