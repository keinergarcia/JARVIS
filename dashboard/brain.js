(() => {
  "use strict";

  const TOKEN = document.querySelector('meta[name="jarvis-token"]')?.content || "";
  const API = "/api/brain";
  const canvas = document.getElementById("brain-canvas");
  const ctx = canvas.getContext("2d", { alpha: true });
  const $ = (id) => document.getElementById(id);
  const qsa = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  const KIND_COLORS = {
    episode: "#4de2ff",
    semantic: "#7dd3fc",
    procedural: "#39ffd0",
    decision: "#ffc46b",
    solution: "#6ef2c2",
    document: "#a78bfa",
    document_chunk: "#8b7cf6",
    project: "#ff8fb3",
    entity: "#7296a8",
    default: "#6b8797",
  };

  const RELATION_COLORS = {
    MENTIONS: "rgba(77,226,255,0.20)",
    RELATED_TO: "rgba(57,255,208,0.18)",
    PART_OF: "rgba(167,139,250,0.22)",
    PRECEDES: "rgba(255,196,107,0.18)",
    DERIVED_FROM: "rgba(110,242,194,0.20)",
    ABOUT: "rgba(255,143,179,0.18)",
  };

  const state = {
    nodes: [],
    edges: [],
    nodeMap: new Map(),
    selected: null,
    hover: null,
    projected: [],
    filters: { kind: "", project: "", search: "", minConfidence: 0, since: 0 },
    camera: { yaw: 0.45, pitch: -0.18, zoom: 1, panX: 0, panY: 0 },
    dragging: false,
    dragMoved: 0,
    lastPointer: { x: 0, y: 0 },
    pointerDown: false,
    pulse: 0,
    lastEventId: "",
    status: null,
    raf: 0,
    width: 0,
    height: 0,
    dpr: 1,
    time: 0,
    loading: false,
  };

  function toast(message) {
    const el = $("toast");
    if (!el) return;
    el.textContent = message;
    el.classList.add("show");
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => el.classList.remove("show"), 2600);
  }

  async function api(path, options = {}) {
    const headers = { "X-JARVIS-Token": TOKEN, ...(options.headers || {}) };
    const response = await fetch(`${API}${path}`, { ...options, headers });
    if (!response.ok) {
      let detail = `${response.status}`;
      try { detail = (await response.json()).detail || detail; } catch (_) { /* noop */ }
      throw new Error(detail);
    }
    return response.json();
  }

  function hash(value) {
    let h = 2166136261;
    const text = String(value || "");
    for (let i = 0; i < text.length; i += 1) {
      h ^= text.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return h >>> 0;
  }

  function colorFor(node) {
    return KIND_COLORS[node.kind] || KIND_COLORS.default;
  }

  function radiusFor(node) {
    const degree = Number(node.degree || 0);
    const importance = Number(node.importance || 0.5);
    return 2.6 + Math.sqrt(Math.max(1, degree)) * 1.5 + importance * 3.2;
  }

  function ringFor(kind) {
    if (kind === "project") return 64;
    if (kind === "entity") return 300;
    if (kind === "document" || kind === "document_chunk") return 238;
    if (kind === "episode") return 150;
    if (kind === "semantic" || kind === "procedural" || kind === "decision" || kind === "solution") return 198;
    return 220;
  }

  function layoutNodes(nodes, edges) {
    const count = nodes.length;
    const golden = Math.PI * (3 - Math.sqrt(5));
    const degree = new Map();
    edges.forEach((edge) => {
      degree.set(edge.src, (degree.get(edge.src) || 0) + 1);
      degree.set(edge.dst, (degree.get(edge.dst) || 0) + 1);
    });
    nodes.forEach((node, index) => {
      node.degree = degree.get(node.id) || 0;
      const seed = hash(node.id);
      const ring = ringFor(node.kind) + ((seed % 100) / 100) * 28;
      const angle = index * golden + ((seed % 360) * Math.PI) / 180;
      node.x = Math.cos(angle) * ring;
      node.z = Math.sin(angle) * ring;
      node.y = (((seed >>> 8) % 200) / 100 - 1) * ring * 0.58;
      node.vx = 0;
      node.vy = 0;
      node.vz = 0;
    });
    // Solo unas pocas etiquetas: el resto se lee al pasar el cursor o al
    // seleccionar el nodo. Evita la maraña de texto en el centro.
    state.labelIds = new Set(
      nodes
        .slice()
        .sort((a, b) => (
          (Number(b.importance || 0) * 2 + Math.min(8, b.degree || 0) * 0.12)
          - (Number(a.importance || 0) * 2 + Math.min(8, a.degree || 0) * 0.12)
        ))
        .slice(0, 12)
        .map((node) => node.id)
    );
    // Relaxación determinista y acotada; no bloquea el hilo de la API.
    const iterations = count > 220 ? 15 : 26;
    for (let step = 0; step < iterations; step += 1) {
      for (let i = 0; i < count; i += 1) {
        const a = nodes[i];
        for (let j = i + 1; j < count; j += 1) {
          const b = nodes[j];
          let dx = b.x - a.x;
          let dy = b.y - a.y;
          let dz = b.z - a.z;
          const dist2 = dx * dx + dy * dy + dz * dz + 0.01;
          if (dist2 > 9000) continue;
          const force = 36 / dist2;
          dx *= force; dy *= force; dz *= force;
          a.vx -= dx; a.vy -= dy; a.vz -= dz;
          b.vx += dx; b.vy += dy; b.vz += dz;
        }
      }
      edges.forEach((edge) => {
        const a = state.nodeMap.get(edge.src);
        const b = state.nodeMap.get(edge.dst);
        if (!a || !b) return;
        const dx = (b.x - a.x) * 0.004;
        const dy = (b.y - a.y) * 0.004;
        const dz = (b.z - a.z) * 0.004;
        a.vx += dx; a.vy += dy; a.vz += dz;
        b.vx -= dx; b.vy -= dy; b.vz -= dz;
      });
      nodes.forEach((node) => {
        node.vx += -node.x * 0.0007;
        node.vy += -node.y * 0.0007;
        node.vz += -node.z * 0.0007;
        node.x += Math.max(-4, Math.min(4, node.vx));
        node.y += Math.max(-4, Math.min(4, node.vy));
        node.z += Math.max(-4, Math.min(4, node.vz));
        node.vx *= 0.72; node.vy *= 0.72; node.vz *= 0.72;
      });
    }
  }

  function resize() {
    const rect = canvas.getBoundingClientRect();
    state.dpr = Math.min(window.devicePixelRatio || 1, 2);
    state.width = rect.width;
    state.height = rect.height;
    canvas.width = Math.round(rect.width * state.dpr);
    canvas.height = Math.round(rect.height * state.dpr);
    ctx.setTransform(state.dpr, 0, 0, state.dpr, 0, 0);
    // Escala de encuadre: deja libre el espacio que ocupan los paneles para
    // que el grafo no quede escondido detrás del cristal en pantallas medias.
    const reserved = state.width > 1180 ? 620 : state.width > 860 ? 560 : 40;
    const fitWidth = (state.width - reserved) / 760;
    const fitHeight = state.height / 820;
    state.fit = Math.max(0.42, Math.min(1, Math.min(fitWidth, fitHeight)));
  }

  function projectPoint(x, y, z) {
    const cy = Math.cos(state.camera.yaw);
    const sy = Math.sin(state.camera.yaw);
    const cp = Math.cos(state.camera.pitch);
    const sp = Math.sin(state.camera.pitch);
    const x1 = x * cy - z * sy;
    const z1 = x * sy + z * cy;
    const y1 = y * cp - z1 * sp;
    const z2 = y * sp + z1 * cp;
    const focal = 780;
    const depth = z2 + 640;
    const scale = (focal * (state.fit || 1)) / Math.max(90, depth);
    return {
      x: state.width / 2 + x1 * state.camera.zoom * scale + state.camera.panX,
      y: state.height / 2 + y1 * state.camera.zoom * scale + state.camera.panY,
      scale,
      depth: z2,
    };
  }

  function brainPath(cx, cy, w, h) {
    ctx.beginPath();
    ctx.moveTo(cx - w * 0.05, cy - h * 0.48);
    ctx.bezierCurveTo(cx - w * 0.68, cy - h * 0.64, cx - w * 0.98, cy - h * 0.08, cx - w * 0.70, cy + h * 0.22);
    ctx.bezierCurveTo(cx - w * 0.60, cy + h * 0.56, cx - w * 0.16, cy + h * 0.60, cx - w * 0.02, cy + h * 0.42);
    ctx.bezierCurveTo(cx + w * 0.16, cy + h * 0.60, cx + w * 0.60, cy + h * 0.56, cx + w * 0.70, cy + h * 0.22);
    ctx.bezierCurveTo(cx + w * 0.98, cy - h * 0.08, cx + w * 0.68, cy - h * 0.64, cx + w * 0.05, cy - h * 0.48);
    ctx.bezierCurveTo(cx + w * 0.015, cy - h * 0.40, cx - w * 0.015, cy - h * 0.40, cx - w * 0.05, cy - h * 0.48);
    ctx.closePath();
  }

  function drawCore(time) {
    const cx = state.width / 2 + state.camera.panX;
    const cy = state.height / 2 + state.camera.panY;
    const base = 104 * state.camera.zoom * (state.fit || 1);
    const pulse = 1 + Math.sin(time * 0.0017) * 0.035 + state.pulse * 0.16;
    const w = base * 1.25 * pulse;
    const h = base * 0.86 * pulse;
    ctx.save();

    const glow = ctx.createRadialGradient(cx, cy, 2, cx, cy, base * 3.1);
    glow.addColorStop(0, "rgba(77,226,255,0.20)");
    glow.addColorStop(0.35, "rgba(26,126,168,0.10)");
    glow.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = glow;
    ctx.beginPath();
    ctx.arc(cx, cy, base * 3.1, 0, Math.PI * 2);
    ctx.fill();

    // Halo de escaneo y anillos de contexto.
    ctx.strokeStyle = "rgba(77,226,255,0.20)";
    ctx.lineWidth = 0.8;
    for (let ring = 1; ring <= 3; ring += 1) {
      ctx.beginPath();
      ctx.ellipse(cx, cy, w * (0.82 + ring * 0.17), h * (0.34 + ring * 0.10), time * 0.00014 * ring, 0, Math.PI * 2);
      ctx.stroke();
    }

    // Cerebro holográfico: contorno, hemisferios y circunvoluciones.
    brainPath(cx, cy, w, h);
    const fill = ctx.createRadialGradient(cx - w * 0.12, cy - h * 0.16, 3, cx, cy, w);
    fill.addColorStop(0, "rgba(77,226,255,0.22)");
    fill.addColorStop(0.55, "rgba(21,111,150,0.10)");
    fill.addColorStop(1, "rgba(0,8,14,0.02)");
    ctx.fillStyle = fill;
    ctx.fill();
    ctx.strokeStyle = "rgba(139,240,255,0.72)";
    ctx.lineWidth = 1.2;
    ctx.shadowColor = "rgba(77,226,255,0.55)";
    ctx.shadowBlur = 18;
    ctx.stroke();
    ctx.shadowBlur = 0;

    ctx.save();
    brainPath(cx, cy, w, h);
    ctx.clip();
    ctx.strokeStyle = "rgba(77,226,255,0.22)";
    ctx.lineWidth = 0.8;
    for (let fold = 0; fold < 9; fold += 1) {
      const offset = (fold - 4) * h * 0.115;
      ctx.beginPath();
      ctx.moveTo(cx - w * 0.82, cy + offset * 0.95);
      ctx.bezierCurveTo(
        cx - w * 0.4, cy + offset - h * 0.12,
        cx + w * 0.24, cy + offset + h * 0.10,
        cx + w * 0.82, cy + offset * 0.92
      );
      ctx.stroke();
    }
    ctx.strokeStyle = "rgba(163,244,255,0.42)";
    ctx.lineWidth = 1.0;
    ctx.beginPath();
    ctx.moveTo(cx, cy - h * 0.46);
    ctx.bezierCurveTo(cx - w * 0.05, cy - h * 0.2, cx + w * 0.06, cy + h * 0.16, cx, cy + h * 0.43);
    ctx.stroke();
    const scanY = cy - h * 0.5 + ((time * 0.045) % (h * 1.05));
    const scan = ctx.createLinearGradient(0, scanY - 5, 0, scanY + 5);
    scan.addColorStop(0, "rgba(77,226,255,0)");
    scan.addColorStop(0.5, "rgba(163,244,255,0.18)");
    scan.addColorStop(1, "rgba(77,226,255,0)");
    ctx.fillStyle = scan;
    ctx.fillRect(cx - w, scanY - 5, w * 2, 10);
    ctx.restore();

    // Sinapsis: partículas deterministas que orbitan el núcleo.
    for (let i = 0; i < 54; i += 1) {
      const seed = hash(`core-${i}`);
      const angle = (i / 54) * Math.PI * 2 + time * 0.00018 * (1 + (seed % 3));
      const radial = 0.28 + ((seed % 100) / 100) * 0.76;
      const px = cx + Math.cos(angle) * w * radial * 0.82;
      const py = cy + Math.sin(angle) * h * radial * 0.7;
      const alpha = 0.18 + ((seed >>> 8) % 60) / 100;
      ctx.fillStyle = `rgba(139,240,255,${alpha})`;
      ctx.beginPath();
      ctx.arc(px, py, 1 + (seed % 2), 0, Math.PI * 2);
      ctx.fill();
    }

    ctx.fillStyle = "rgba(77,226,255,0.95)";
    ctx.beginPath();
    ctx.arc(cx, cy, 3 + state.pulse * 2, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "rgba(163,244,255,0.72)";
    ctx.font = "9px 'Cascadia Code', monospace";
    ctx.textAlign = "center";
    ctx.fillText("JARVIS · BRAIN", cx, cy + h * 1.58);
    ctx.restore();
  }

  function drawCoreOutline(time) {
    const cx = state.width / 2 + state.camera.panX;
    const cy = state.height / 2 + state.camera.panY;
    const base = 104 * state.camera.zoom * (state.fit || 1);
    const pulse = 1 + Math.sin(time * 0.0017) * 0.035 + state.pulse * 0.16;
    ctx.save();
    ctx.globalAlpha = 0.55;
    brainPath(cx, cy, base * 1.25 * pulse, base * 0.86 * pulse);
    ctx.strokeStyle = "rgba(77,226,255,0.42)";
    ctx.lineWidth = 1;
    ctx.shadowColor = "rgba(77,226,255,0.55)";
    ctx.shadowBlur = 14;
    ctx.stroke();
    ctx.restore();
  }

  function drawEdges(nodes, edges) {
    const map = state.nodeMap;
    ctx.save();
    edges.forEach((edge) => {
      const a = map.get(edge.src);
      const b = map.get(edge.dst);
      if (!a || !b || a.sx == null || b.sx == null) return;
      const depth = (a.depth + b.depth) / 2;
      const alpha = Math.max(0.025, Math.min(0.34, 0.26 - depth / 5000));
      ctx.strokeStyle = RELATION_COLORS[edge.relation] || `rgba(120,160,180,${alpha})`;
      ctx.globalAlpha = alpha;
      ctx.lineWidth = Math.max(0.35, Math.min(1.4, 0.4 + Number(edge.weight || 0.3) * 1.3));
      ctx.beginPath();
      ctx.moveTo(a.sx, a.sy);
      ctx.lineTo(b.sx, b.sy);
      ctx.stroke();
    });
    ctx.restore();
  }

  function drawNode(node, time) {
    const x = node.sx;
    const y = node.sy;
    const selected = state.selected === node.id;
    const hover = state.hover === node.id;
    const base = radiusFor(node) * Math.max(0.55, Math.min(1.55, node.scale || 1));
    const color = colorFor(node);
    const pulse = selected ? 1 + Math.sin(time * 0.005) * 0.12 : 1;
    const radius = base * pulse;
    ctx.save();
    if (selected || hover) {
      const glow = ctx.createRadialGradient(x, y, 0, x, y, radius * 5.5);
      glow.addColorStop(0, `${color}88`);
      glow.addColorStop(0.35, `${color}22`);
      glow.addColorStop(1, "rgba(0,0,0,0)");
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(x, y, radius * 5.5, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.fillStyle = color;
    ctx.globalAlpha = Math.max(0.45, Math.min(1, 1 - (node.depth || 0) / 1600));
    ctx.beginPath();
    ctx.arc(x, y, radius, 0, Math.PI * 2);
    ctx.fill();
    ctx.globalAlpha = 1;
    ctx.strokeStyle = selected ? "#ffffff" : `${color}66`;
    ctx.lineWidth = selected ? 1.8 : 0.7;
    ctx.beginPath();
    ctx.arc(x, y, radius + (selected ? 4 : 1.4), 0, Math.PI * 2);
    ctx.stroke();
    const showLabel = selected || hover || (state.width >= 620 && state.labelIds?.has(node.id));
    if (showLabel) {
      const label = String(node.title || "").slice(0, selected ? 52 : 30);
      ctx.font = `${selected ? 12 : 10}px 'Segoe UI', sans-serif`;
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      const textX = x + radius + 6;
      const textY = y;
      if (!selected) {
        const width = ctx.measureText(label).width;
        ctx.fillStyle = "rgba(2, 9, 14, 0.62)";
        ctx.fillRect(textX - 3, textY - 7, width + 6, 14);
      }
      ctx.fillStyle = selected ? "#eafcff" : "rgba(216,246,255,0.82)";
      ctx.fillText(label, textX, textY);
    }
    ctx.restore();
  }

  function render(time) {
    state.time = time;
    if (!state.width || !state.height) resize();
    ctx.clearRect(0, 0, state.width, state.height);
    state.pulse *= 0.94;

    const nodes = state.nodes;
    state.projected = [];
    nodes.forEach((node) => {
      const projection = projectPoint(node.x, node.y, node.z);
      node.sx = projection.x;
      node.sy = projection.y;
      node.scale = projection.scale;
      node.depth = projection.depth;
    });
    const sorted = nodes.slice().sort((a, b) => b.depth - a.depth);
    drawCore(time);
    drawEdges(nodes, state.edges);
    sorted.forEach((node) => drawNode(node, time));
    drawCoreOutline(time);

    if (!nodes.length) {
      ctx.save();
      ctx.fillStyle = "rgba(163,244,255,0.66)";
      ctx.font = "13px 'Segoe UI', sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("Sin recuerdos cargados todavía", state.width / 2, state.height / 2 + 112);
      ctx.fillStyle = "rgba(118,149,165,0.8)";
      ctx.font = "10px 'Cascadia Code', monospace";
      ctx.fillText("Habla con JARVIS o ingesta un documento en /api/brain/ingest", state.width / 2, state.height / 2 + 132);
      ctx.restore();
    }
    state.raf = requestAnimationFrame(render);
  }

  function pickNode(x, y) {
    let best = null;
    let bestDistance = Infinity;
    state.nodes.forEach((node) => {
      if (node.sx == null) return;
      const radius = Math.max(8, radiusFor(node) * Math.max(0.55, Math.min(1.55, node.scale || 1)) + 5);
      const dx = x - node.sx;
      const dy = y - node.sy;
      const distance = Math.sqrt(dx * dx + dy * dy);
      if (distance <= radius && distance < bestDistance) {
        best = node;
        bestDistance = distance;
      }
    });
    return best;
  }

  function selectNode(nodeId) {
    state.selected = nodeId;
    const node = state.nodeMap.get(nodeId);
    if (!node) return;
    document.body.classList.add("detail-open");
    $("detail-empty").hidden = true;
    $("detail-content").hidden = false;
    $("detail-kind").textContent = String(node.kind || "memoria").toUpperCase();
    $("detail-title").textContent = node.title || "Recuerdo";
    const meta = $("detail-meta");
    meta.textContent = "";
    const values = [
      `fuente: ${node.source_path || node.source_type || "local"}`,
      `fecha: ${formatDate(node.updated_at)}`,
      `confianza: ${(Number(node.confidence || 0) * 100).toFixed(0)}%`,
      `versión: ${node.version || 1}`,
    ];
    values.forEach((value) => {
      const span = document.createElement("span");
      span.textContent = value;
      meta.appendChild(span);
    });
    $("detail-body").textContent = String(node.content || "").slice(0, 24000);
    const entities = $("detail-entities");
    entities.textContent = "";
    (node.entities || []).slice(0, 24).forEach((entity) => {
      const chip = document.createElement("span");
      chip.className = "chip";
      chip.textContent = entity.name;
      entities.appendChild(chip);
    });
    $("detail-entities-section").hidden = !(node.entities || []).length;
    const connections = $("detail-connections");
    connections.textContent = "";
    (node.connections || []).slice(0, 30).forEach((connection) => {
      const row = document.createElement("button");
      row.className = "connection-row";
      row.type = "button";
      const strong = document.createElement("strong");
      strong.textContent = connection.neighbor_title || connection.neighbor_id;
      const span = document.createElement("span");
      span.textContent = `${connection.relation} · ${connection.neighbor_kind || ""}`;
      row.append(strong, span);
      row.addEventListener("click", () => selectNode(connection.neighbor_id));
      connections.appendChild(row);
    });
    if (!(node.connections || []).length) {
      const empty = document.createElement("span");
      empty.className = "muted";
      empty.textContent = "Sin conexiones registradas.";
      connections.appendChild(empty);
    }
    const versions = $("detail-versions");
    versions.textContent = "";
    (node.versions || []).slice(0, 12).forEach((version) => {
      const row = document.createElement("div");
      row.className = "version-row";
      const label = document.createElement("strong");
      label.textContent = `v${version.version} · ${formatDate(version.created_at)}`;
      const span = document.createElement("span");
      span.textContent = version.reason || "";
      row.append(label, span);
      versions.appendChild(row);
    });
    if (!(node.versions || []).length) {
      const empty = document.createElement("span");
      empty.className = "muted";
      empty.textContent = "Sin historial.";
      versions.appendChild(empty);
    }
    $("feedback-status").textContent = "";
  }

  async function openNode(nodeId) {
    try {
      const data = await api(`/node/${encodeURIComponent(nodeId)}`);
      const node = data.node;
      state.nodeMap.set(node.id, { ...(state.nodeMap.get(node.id) || {}), ...node });
      const index = state.nodes.findIndex((item) => item.id === node.id);
      if (index >= 0) state.nodes[index] = { ...state.nodes[index], ...node };
      selectNode(node.id);
    } catch (error) {
      toast(`No se pudo abrir el recuerdo: ${error.message}`);
    }
  }

  function formatDate(value) {
    if (!value) return "—";
    try {
      return new Date(Number(value) * 1000).toLocaleString("es-ES", { dateStyle: "medium", timeStyle: "short" });
    } catch (_) {
      return "—";
    }
  }

  async function loadGraph() {
    if (state.loading) return;
    state.loading = true;
    try {
      const params = new URLSearchParams({ limit: "280" });
      if (state.filters.kind) params.set("kind", state.filters.kind);
      if (state.filters.project) params.set("project", state.filters.project);
      if (state.filters.search) params.set("search", state.filters.search);
      if (state.filters.minConfidence) params.set("min_confidence", String(state.filters.minConfidence));
      if (state.filters.since) params.set("since", String(state.filters.since));
      const data = await api(`/graph?${params.toString()}`);
      state.nodes = data.nodes || [];
      state.edges = data.edges || [];
      state.nodeMap = new Map(state.nodes.map((node) => [node.id, node]));
      layoutNodes(state.nodes, state.edges);
      if (state.selected && !state.nodeMap.has(state.selected)) {
        state.selected = null;
        document.body.classList.remove("detail-open");
        $("detail-content").hidden = true;
        $("detail-empty").hidden = false;
      }
      const stats = data.stats || {};
      const kinds = stats.kinds || {};
      $("search-hint").textContent = `${state.nodes.length} nodos · ${state.edges.length} conexiones · ${Object.keys(kinds).length} tipos`;
      await loadProjects();
    } catch (error) {
      toast(`Memoria no disponible: ${error.message}`);
    } finally {
      state.loading = false;
    }
  }

  async function loadStatus() {
    try {
      const data = await api("/status");
      state.status = data;
      const dot = $("health-dot");
      dot.className = `health-dot ${data.started ? "online" : ""}`;
      $("health-label").textContent = data.started ? "BRAIN ONLINE" : "BRAIN DETENIDO";
      $("health-queue").textContent = `cola ${data.queue_size || 0}`;
      $("health-nodes").textContent = `${data.metrics?.active_nodes || 0} nodos`;
      $("metric-nodes").textContent = String(data.metrics?.active_nodes || 0);
      $("metric-edges").textContent = String(data.metrics?.edges || 0);
      $("metric-docs").textContent = String(data.metrics?.sources || 0);
      $("metric-queue").textContent = String(data.queue_size || 0);
      $("metric-db").textContent = ((data.metrics?.db_bytes || 0) / 1048576).toFixed(1);
      if (data.last_error) $("search-hint").textContent = `aviso: ${String(data.last_error).slice(0, 90)}`;
    } catch (error) {
      $("health-dot").className = "health-dot offline";
      $("health-label").textContent = "BRAIN OFFLINE";
      $("search-hint").textContent = "El cerebro no responde; JARVIS LIVE sigue funcionando.";
    }
  }

  async function loadProjects() {
    try {
      const data = await api("/projects");
      const select = $("project-select");
      const current = state.filters.project;
      select.textContent = "";
      const all = document.createElement("option");
      all.value = "";
      all.textContent = "Todos los proyectos";
      select.appendChild(all);
      const list = $("project-list");
      list.textContent = "";
      (data.projects || []).slice(0, 12).forEach((project) => {
        const option = document.createElement("option");
        option.value = project.project;
        option.textContent = `${project.project} (${project.nodes})`;
        select.appendChild(option);
        const row = document.createElement("button");
        row.type = "button";
        row.className = "project-row";
        const name = document.createElement("strong");
        name.textContent = project.project;
        const count = document.createElement("span");
        count.textContent = `${project.nodes} nodos · ${project.documents} docs`;
        row.append(name, count);
        row.addEventListener("click", () => {
          state.filters.project = project.project;
          select.value = project.project;
          loadGraph();
        });
        list.appendChild(row);
      });
      select.value = current;
      if (!(data.projects || []).length) {
        const empty = document.createElement("span");
        empty.className = "muted";
        empty.textContent = "Sin proyectos todavía.";
        list.appendChild(empty);
      }
    } catch (_) { /* la lista es secundaria */ }
  }

  async function loadSources() {
    try {
      const data = await api("/sources?limit=12");
      const list = $("source-list");
      list.textContent = "";
      (data.sources || []).slice(0, 8).forEach((source) => {
        const row = document.createElement("div");
        row.className = `source-row ${source.status === "error" ? "error" : ""}`;
        const dot = document.createElement("i");
        const label = document.createElement("span");
        label.textContent = String(source.path || "").split(/[\\/]/).slice(-2).join("/");
        label.title = source.path || "";
        row.append(dot, label);
        list.appendChild(row);
      });
      if (!(data.sources || []).length) {
        const empty = document.createElement("span");
        empty.className = "muted";
        empty.textContent = "Sin fuentes indexadas.";
        list.appendChild(empty);
      }
    } catch (_) { /* noop */ }
  }

  async function loadTimeline() {
    try {
      const data = await api("/timeline?limit=40");
      const items = data.items || [];
      const timeline = $("timeline");
      timeline.textContent = "";
      items.slice(0, 40).forEach((item) => {
        const node = item.node || {};
        const bar = document.createElement("button");
        bar.type = "button";
        bar.className = `timeline-item ${node.kind || "event"}`;
        bar.title = `${node.title || item.event?.summary || ""} · ${formatDate(item.ts)}`;
        bar.addEventListener("click", () => {
          if (node.id) openNode(node.id);
        });
        timeline.appendChild(bar);
      });
      $("timeline-label").textContent = items.length ? `${items.length} eventos recientes` : "sin actividad";
    } catch (_) { /* noop */ }
  }

  async function loadEvents() {
    try {
      const data = await api("/events?limit=8");
      const feed = $("learning-feed");
      feed.textContent = "";
      (data.events || []).slice(0, 5).forEach((event) => {
        const row = document.createElement("div");
        row.className = "feed-item";
        const pulse = document.createElement("span");
        pulse.className = "pulse";
        const label = document.createElement("b");
        label.textContent = String(event.summary || event.type || "").slice(0, 72);
        const time = document.createElement("time");
        time.textContent = formatDate(event.ts).split(", ").pop() || "";
        row.append(pulse, label, time);
        feed.appendChild(row);
      });
      const latest = data.events?.[0]?.id || "";
      if (state.lastEventId && latest && latest !== state.lastEventId) state.pulse = 1;
      state.lastEventId = latest || state.lastEventId;
    } catch (_) { /* noop */ }
  }

  async function refreshAll() {
    await Promise.all([loadStatus(), loadGraph(), loadSources(), loadTimeline(), loadEvents()]);
  }

  // ------------------------------------------------------------------ interactions
  canvas.addEventListener("pointerdown", (event) => {
    state.pointerDown = true;
    state.dragging = true;
    state.dragMoved = 0;
    state.lastPointer = { x: event.clientX, y: event.clientY };
    canvas.setPointerCapture?.(event.pointerId);
  });

  canvas.addEventListener("pointermove", (event) => {
    if (!state.pointerDown) {
      const node = pickNode(event.clientX, event.clientY);
      state.hover = node?.id || null;
      canvas.style.cursor = node ? "pointer" : "grab";
      return;
    }
    const dx = event.clientX - state.lastPointer.x;
    const dy = event.clientY - state.lastPointer.y;
    state.dragMoved += Math.abs(dx) + Math.abs(dy);
    state.lastPointer = { x: event.clientX, y: event.clientY };
    if (event.shiftKey || event.buttons === 2 || event.buttons === 4) {
      state.camera.panX += dx;
      state.camera.panY += dy;
    } else {
      state.camera.yaw += dx * 0.006;
      state.camera.pitch = Math.max(-1.35, Math.min(1.35, state.camera.pitch + dy * 0.006));
    }
  });

  canvas.addEventListener("pointerup", (event) => {
    state.pointerDown = false;
    const moved = state.dragMoved;
    state.dragging = false;
    if (moved < 5) {
      const node = pickNode(event.clientX, event.clientY);
      if (node) openNode(node.id);
    }
  });

  canvas.addEventListener("pointercancel", () => {
    state.pointerDown = false;
    state.dragging = false;
  });

  canvas.addEventListener("wheel", (event) => {
    event.preventDefault();
    const factor = Math.exp(-event.deltaY * 0.0012);
    state.camera.zoom = Math.max(0.38, Math.min(2.6, state.camera.zoom * factor));
  }, { passive: false });

  canvas.addEventListener("dblclick", () => {
    state.camera = { yaw: 0.45, pitch: -0.18, zoom: 1, panX: 0, panY: 0 };
    toast("Cámara restablecida");
  });

  window.addEventListener("resize", resize);

  let searchTimer = 0;
  $("brain-search").addEventListener("input", (event) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.filters.search = event.target.value.trim();
      loadGraph();
    }, 320);
  });

  qsa("#kind-chips .chip").forEach((button) => {
    button.addEventListener("click", () => {
      qsa("#kind-chips .chip").forEach((item) => item.classList.remove("active"));
      button.classList.add("active");
      state.filters.kind = button.dataset.kind || "";
      loadGraph();
    });
  });

  $("project-select").addEventListener("change", (event) => {
    state.filters.project = event.target.value;
    loadGraph();
  });

  $("confidence-range").addEventListener("input", (event) => {
    state.filters.minConfidence = Number(event.target.value);
    $("confidence-value").textContent = state.filters.minConfidence.toFixed(2);
  });
  $("confidence-range").addEventListener("change", loadGraph);

  const timeWindows = [0, 1, 7, 30, 365, 1825];
  const timeLabels = ["TODO", "24 H", "7 D", "30 D", "1 AÑO", "5 AÑOS"];
  $("time-range").addEventListener("input", (event) => {
    const index = Number(event.target.value);
    $("time-value").textContent = timeLabels[index] || "TODO";
    state.filters.since = timeWindows[index] ? Math.floor(Date.now() / 1000 - timeWindows[index] * 86400) : 0;
  });
  $("time-range").addEventListener("change", loadGraph);

  $("clear-filters").addEventListener("click", () => {
    state.filters = { kind: "", project: "", search: "", minConfidence: 0, since: 0 };
    $("brain-search").value = "";
    $("confidence-range").value = "0";
    $("confidence-value").textContent = "0.00";
    $("time-range").value = "0";
    $("time-value").textContent = "TODO";
    $("project-select").value = "";
    qsa("#kind-chips .chip").forEach((item) => item.classList.toggle("active", !item.dataset.kind));
    loadGraph();
  });

  $("mobile-filters").addEventListener("click", () => {
    document.body.classList.toggle("filters-open");
  });

  $("refresh-projects").addEventListener("click", () => {
    loadProjects();
    toast("Proyectos actualizados");
  });

  $("scan-sources").addEventListener("click", async () => {
    try {
      await api("/scan", { method: "POST" });
      toast("Escaneo de fuentes encolado");
      setTimeout(() => { loadStatus(); loadSources(); loadGraph(); }, 2500);
    } catch (error) {
      toast(`No se pudo escanear: ${error.message}`);
    }
  });

  $("detail-close").addEventListener("click", () => {
    state.selected = null;
    document.body.classList.remove("detail-open");
    $("detail-content").hidden = true;
    $("detail-empty").hidden = false;
  });

  let feedbackRating = 0;
  qsa("[data-feedback]").forEach((button) => {
    button.addEventListener("click", () => {
      feedbackRating = Number(button.dataset.feedback || 0);
      qsa("[data-feedback]").forEach((item) => item.style.borderColor = "");
      button.style.borderColor = "var(--brain-cyan)";
    });
  });

  $("feedback-send").addEventListener("click", async () => {
    if (!state.selected || !feedbackRating) {
      toast("Selecciona un nodo y un voto");
      return;
    }
    try {
      await api("/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          node_id: state.selected,
          rating: feedbackRating,
          comment: $("feedback-comment").value.trim(),
        }),
      });
      $("feedback-status").textContent = "Feedback guardado. Confianza actualizada.";
      $("feedback-comment").value = "";
      feedbackRating = 0;
      await openNode(state.selected);
      loadStatus();
    } catch (error) {
      $("feedback-status").textContent = `Error: ${error.message}`;
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "/" && document.activeElement?.id !== "brain-search") {
      event.preventDefault();
      $("brain-search").focus();
    }
    if (event.key === "Escape") {
      $("detail-content").hidden = true;
      $("detail-empty").hidden = false;
      state.selected = null;
      document.body.classList.remove("detail-open");
    }
    if (event.key.toLowerCase() === "r" && document.activeElement?.tagName !== "INPUT") {
      state.camera = { yaw: 0.45, pitch: -0.18, zoom: 1, panX: 0, panY: 0 };
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      cancelAnimationFrame(state.raf);
    } else {
      state.raf = requestAnimationFrame(render);
    }
  });

  // --------------------------------------------------------------------- boot
  resize();
  refreshAll();
  state.raf = requestAnimationFrame(render);
  setInterval(() => { if (!document.hidden) loadStatus(); }, 3000);
  setInterval(() => { if (!document.hidden) loadEvents(); }, 4500);
  setInterval(() => { if (!document.hidden) loadTimeline(); }, 9000);
  setInterval(() => { if (!document.hidden) loadSources(); }, 15000);

  // Hook de inspección para pruebas de interfaz y depuración local.
  window.jarvisBrain = {
    state,
    refresh: refreshAll,
    select: openNode,
    reloadGraph: loadGraph,
  };
})();
