# Ratón autónomo en tiempo real

## Qué se ha implementado

`jarvis/mouse.py` contiene un controlador de ratón con trayectoria suave:

- `move_to(x, y, duration)` — movimiento interpolado, no salto.
- `move_rel(dx, dy)` — relativo a la posición actual.
- `click(x, y, button, clicks)`.
- `drag(x1, y1, x2, y2)` — suelta el botón siempre, incluso si falla.
- `scroll(delta)`.
- `follow(target_fn, seconds, hz)` — seguimiento continuo de un objetivo que se
  mueve, con corrección a 60–120 Hz.
- `stop()` — aborta un movimiento en curso.

En el dashboard se activa en:

```text
Privacidad → Control de ratón
```

Está desactivado por defecto. Al activarlo, JARVIS puede mover el cursor; los
clics siguen pasando por la aprobación de acciones existente.

## Por qué `SendInput` y no `SetCursorPos`

`SetCursorPos` teletransporta el puntero: no hay trayectoria, no hay easing y
muchos programas lo detectan como un salto sintético. `jarvis/mouse.py` usa
`SendInput` con:

```text
MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
```

Ventajas:

- **Multi-monitor:** las coordenadas se normalizan sobre el escritorio virtual,
  incluyendo monitores con origen negativo.
- **Sin aceleración del puntero:** un movimiento relativo (`MOUSEEVENTF_MOVE`
  sin absoluto) pasa por la aceleración de Windows y la trayectoria deja de ser
  la calculada. La coordenada absoluta evita ese efecto.
- **DPI:** se usan las métricas del escritorio virtual y la posición real del
  cursor; no se mezclan píxeles físicos con lógicos.

## Trayectoria

- Curva Bézier cúbica con una ligera curvatura perpendicular, para que no sea
  una línea de regla.
- Easing `smoothstep` para acelerar y frenar.
- Duración proporcional a la distancia, entre 0,12 s y 0,9 s.
- Jitter submilimétrico opcional; se puede desactivar (`human=False`) para
  tareas de precisión.
- Pasos a 120 Hz aproximadamente.
- Si el usuario agarra el ratón durante un movimiento autónomo, el controlador
  detecta una desviación >45 px y se detiene: no pelea con la persona.

## Integración con computer-use

El bucle `jarvis/cu/` acepta la acción `move_to` y, antes de un `click` por
coordenadas, acerca el cursor con una trayectoria suave. Así el clic no aparece
de la nada. La verificación de `move_to` comprueba que el cursor quedó a menos
de 12 px del destino.

## API

```http
GET  /api/mouse/status
POST /api/mouse/enable   {"enabled": true, "confirm": true}
POST /api/mouse/move     {"x": 400, "y": 300, "duration": 0.35}
POST /api/mouse/stop
```

Herramientas:

```text
mouse_move (agentes)
jarvis_mouse_status / jarvis_mouse_move (MCP)
```

## Límites reales

- **Juegos con Raw Input o anti-cheat:** pueden ignorar `SendInput`. Para esos
  casos haría falta un dispositivo HID hardware (Arduino/RP2040) que se presente
  como ratón real; no es lo mismo que inyectar eventos.
- **UAC / escritorio seguro:** Windows bloquea la inyección desde un proceso de
  integridad menor. No se debe intentar saltar esa barrera.
- **Aplicaciones elevadas:** si JARVIS no está elevado, no podrá mover el ratón
  sobre una ventana elevada.
- **Accesibilidad:** la velocidad del puntero y la configuración de accesibilidad
  pueden cambiar la percepción; por eso se usa coordenada absoluta.
- **Ética/seguridad:** mover el ratón es inocuo, pero hacer clic no. Los clics
  siguen requiriendo la aprobación de automatización; el movimiento solo se
  habilita explícitamente.

## Pruebas

`tests/test_mouse.py` cubre:

- bloqueo si el control está desactivado;
- trayectoria con destino final correcto;
- límites de pantalla;
- click y drag con liberación del botón;
- seguimiento de un objetivo en movimiento.
