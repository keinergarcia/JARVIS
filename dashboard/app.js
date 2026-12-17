(() => {
  "use strict";

  const TOKEN = (document.querySelector('meta[name="jarvis-token"]')?.content) || "";
  const $ = (id) => document.getElementById(id);
  const REDUCED = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const state = {
    status: null,
    screen: null,
    events: [],
    actions: [],
    selectedMonitor: null,
    previewUrl: "",
    previewRetry: null,
    ws: null,
    wsRetry: null,
    wave: 0,
    targetWave: 0,
    visible: !document.hidden,
    chatOptions: [],
    autonomy: null,
    missions: [],
    approvals: [],
    agents: [],
  };

  function authHeaders(extra = {}) {
    return { "X-JARVIS-Token": TOKEN, ...extra };
  }

  async function api(path, options = {}) {
    const headers = authHeaders(options.headers || {});
    if (typeof options.body === "string" && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    const response = await fetch(path, { ...options, headers });
    if (!response.ok) {
      let detail = `HTTP ${response.status}`;
      try {
        const body = await response.json();
        detail = body.detail || body.error || detail;
      } catch (_) {}
      throw new Error(detail);
    }
    return response.json();
  }

  function toast(message, isError = false) {
    const el = $("toast");
    el.textContent = message;
    el.classList.toggle("error", isError);
    el.classList.add("show");
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => el.classList.remove("show"), 4600);
  }

  function fmtTime(ts) {
    if (!ts) return "--:--";
    return new Date(ts * 1000).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" });
  }

  function fmtBytes(bytes) {
    if (bytes === null || bytes === undefined) return "—";
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`;
    if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
    return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  }

  function fmtUptime(seconds) {
    if (!seconds && seconds !== 0) return "—";
    const total = Math.floor(seconds);
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    return h ? `${h}h ${m}m` : m ? `${m}m ${s}s` : `${s}s`;
  }

  function voiceLabel(value) {
    return {
      idle: "EN ESPERA",
      listening: "ESCUCHANDO",
      thinking: "PROCESANDO",
      processing: "PROCESANDO",
      speaking: "HABLANDO",
      interrupted: "INTERRUMPIDO",
      follow_up: "CONVERSACIÓN ABIERTA",
      muted: "MICRÓFONO SILENCIADO",
      loading: "CARGANDO MODELOS",
      unavailable: "VOZ NO DISPONIBLE",
      disabled: "VOZ DESACTIVADA",
      stopped: "DETENIDO",
    }[value] || String(value || "—").toUpperCase();
  }

  function heroCopy(voice, obs) {
    const stateName = voice.state;
    if (stateName === "listening" || stateName === "follow_up") {
      return ["LE ESTOY ESCUCHANDO", "Hable con naturalidad. Puede decir «JARVIS» para comenzar."];
    }
    if (stateName === "thinking" || stateName === "processing") {
      return ["PROCESANDO", "Estoy consultando el contexto y preparando la respuesta."];
    }
    if (stateName === "interrupted") return ["INTERRUMPIDO", "Le escucho. Espere a que termine de hablar."];
    if (stateName === "speaking") return ["A SU SERVICIO", "Reproduciendo la respuesta por el canal de voz."];
    if (stateName === "muted") return ["MICRÓFONO SILENCIADO", "Active el micrófono cuando desee hablar."];
    if (voice.error) return ["SISTEMA DE VOZ LIMITADO", voice.error];
    if (obs.active) return ["SISTEMAS EN ESPERA", "Diga «JARVIS» para comenzar. La observación está activa."];
    return ["OBSERVACIÓN EN PAUSA", "Reanude la captura o diga «JARVIS» cuando esté listo."];
  }

  function updateStatus(status) {
    if (!status) return;
    state.status = status;
    const voice = status.voice || {};
    const obs = status.observation || {};
    const privacy = status.privacy || {};
    const metrics = status.metrics || {};
    const sys = metrics.system || {};
    const gpu = metrics.gpu || {};
    const capture = obs.capture || {};
    const vlm = status.vlm || {};
    const intelligence = status.intelligence || {};
    const wake = voice.wake || {};
    const vosk = wake.vosk || {};
    const wakeAvailable = !!(wake.available || vosk.available);
    const tts = voice.tts || {};
    const stt = voice.stt || {};
    const mic = voice.microphone || {};
    const output = voice.output || {};
    const active = !!obs.active;
    const muted = !!voice.muted;

    document.body.classList.toggle("listening", voice.state === "listening" || voice.state === "follow_up");
    document.body.classList.toggle("speaking", voice.state === "speaking");
    document.body.classList.toggle("thinking", voice.state === "processing" || voice.state === "thinking");
    document.body.classList.toggle("interrupted", voice.state === "interrupted");
    document.body.classList.toggle("mic-off", muted || !voice.enabled);
    $("vf-state").textContent = voiceLabel(voice.state);
    $("vf-stt").textContent = String(stt.model || "local").toUpperCase();
    $("vf-tts").textContent = "PIPER";
    $("vf-signal").textContent = `${Math.round(Number(voice.audio_level || 0) * 100)}%`;
    $("focus-title").textContent = voiceLabel(voice.state);
    $("system-state").textContent = status.state === "running" ? "EN LÍNEA" : String(status.state || "—").toUpperCase();
    $("system-pill").classList.toggle("offline", status.state !== "running");

    const [title, sub] = heroCopy(voice, obs);
    $("hero-title").textContent = title;
    $("hero-sub").textContent = sub;
    $("voice-state-label").textContent = voiceLabel(voice.state);
    $("voice-state").textContent = voiceLabel(voice.state);
    $("mic-meta").textContent = mic.name ? `${mic.name} · ${mic.samplerate || "?"} Hz` : (voice.error || "Sin micrófono");
    $("stt-meta").textContent = stt.model || "—";
    $("output-meta").textContent = output.name || tts.voice || "—";
    const micSelect = $("mic-select");
    if (micSelect && micSelect.options.length && mic.name && voice.input_device && document.activeElement !== micSelect) {
      const match = Array.from(micSelect.options).find((option) => {
        const value = option.value || "";
        return value === mic.name || mic.name.startsWith(value) || value.startsWith(mic.name);
      });
      if (match && micSelect.value !== match.value) {
        micSelect.value = match.value;
        micSelect.dataset.current = match.value;
      }
    }
    $("last-instruction").textContent = voice.last_instruction || "Diga «JARVIS» o pulse el micrófono para hablar.";
    $("last-response-text").textContent = voice.last_response || "Sin respuesta todavía.";

    if (vosk.available && !wake.available) {
      $("wake-score").textContent = "VOSK";
      $("wake-bar").style.width = wakeAvailable ? "100%" : "0%";
    } else {
      const score = Number(wake.last_score || 0);
      $("wake-score").textContent = score.toFixed(2);
      $("wake-bar").style.width = `${Math.min(100, Math.max(0, score * 100))}%`;
    }

    $("toggle-observation").textContent = active ? "Pausar observación" : "Reanudar observación";
    $("toggle-mute").textContent = muted ? "Activar micrófono" : "Silenciar micrófono";
    $("toggle-mute").disabled = !voice.enabled;
    $("enable-voice").hidden = !!voice.enabled;
    $("manual-listen").disabled = muted || !voice.enabled;
    $("analyze-screen").disabled = !active;
    $("test-voice").disabled = !voice.enabled;
    $("voice-note").textContent =
      "La activación por palabra es local. No se guarda audio. JARVIS puede ver y analizar toda la pantalla.";

    $("obs-state").textContent = active ? "CAPTURANDO" : "EN PAUSA";
    $("obs-detail").textContent = active
      ? `${capture.backend_requested || "auto"} · ${status.capture_fps_actual || 0} fps · ${(capture.monitors || []).length} monitor(es)`
      : "La memoria visual está detenida";
    $("model-name").textContent = intelligence.last_model
      || intelligence.model
      || (intelligence.provider === "auto" ? "Selección automática" : "Sin modelo seleccionado");
    const lastUsed = intelligence.last_model
      ? `Último usado vía: ${intelligence.last_provider || "—"}`
      : "Aún no hay una respuesta registrada";
    $("model-provider").textContent = intelligence.provider
      ? `Seleccionado: ${intelligence.provider} · ${lastUsed}`
      : lastUsed;
    const visionModels = (vlm.local && vlm.local.vision_models) || [];
    const loadedVision = visionModels.find((model) => model.state === "loaded");
    const localInstalled = vlm.local && vlm.local.installed;
    $("vlm-name").textContent = (vlm.local && vlm.local.vision_model)
      || (localInstalled === false ? "VLM no instalado" : "Sin modelo cargado");
    $("vlm-state").textContent = loadedVision
      ? `CARGADO · ${loadedVision.quantization || ""}`.trim()
      : localInstalled === false
        ? "ELIMINADO DEL DISCO"
        : (vlm.cloud_enabled ? "Descargado · nube autorizada" : "Descargado · solo OCR/UIA");
    const maintenance = status.maintenance || {};
    $("maintenance-state").textContent = maintenance.enabled ? "AUTO" : "OFF";
    const lastUnload = Number(vlm.last_unload || maintenance.last_unload || 0);
    $("maintenance-detail").textContent = lastUnload
      ? `Última liberación ${new Date(lastUnload * 1000).toLocaleTimeString("es-ES")}`
      : loadedVision
        ? `VLM inactivo ${Math.round(Number(maintenance.vlm_idle_seconds || 0))}s`
        : "Sin modelos locales cargados";
    $("cleanup-now").disabled = false;
    $("vision-unload").disabled = !loadedVision || Number(vlm.active_requests || 0) > 0;
    $("vision-load").disabled = localInstalled === false || Number(vlm.active_requests || 0) > 0;
    $("vision-remove").disabled = localInstalled === false || Number(vlm.active_requests || 0) > 0;

    const cpu = Number(sys.cpu_percent || 0);
    const ram = Number(sys.ram_percent || 0);
    const vram = Number(gpu.memory_percent || 0);
    $("cpu-bar").style.width = `${cpu}%`;
    $("ram-bar").style.width = `${ram}%`;
    $("gpu-bar").style.width = `${vram}%`;
    $("cpu-val").textContent = `${cpu.toFixed(0)}%`;
    $("ram-val").textContent = `${ram.toFixed(0)}%`;
    $("gpu-val").textContent = gpu.available ? `${vram.toFixed(0)}%` : "—";
    $("gpu-name").textContent = gpu.name || "No disponible";
    $("gpu-temp").textContent = gpu.available ? `${gpu.temperature_c} °C` : "—";
    $("proc-ram").textContent = fmtBytes((sys.process_ram_mb || 0) * 1024 * 1024);
    $("data-size").textContent = fmtBytes(sys.data_bytes || 0);
    $("uptime").textContent = `UPTIME ${fmtUptime(status.uptime_seconds)}`;
    const memory = status.memory || {};
    $("db-size").textContent = fmtBytes(memory.db_bytes || 0);
    $("event-count").textContent = (memory.counts && memory.counts.events) || state.events.length || 0;

    $("toggle-cloud").checked = !!privacy.cloud_images;
    $("toggle-actions").checked = !!privacy.allow_desktop_actions;
    $("retention-days").value = privacy.retention_days || 2;
    $("privacy-badge").textContent = privacy.cloud_images ? "NUBE AUTORIZADA" : "LOCAL";
    $("privacy-badge").className = `chip ${privacy.cloud_images ? "warn" : "ok"}`;
    $("privacy-note").textContent =
      "Sin censura visual: JARVIS puede ver y analizar toda la pantalla. El audio no se guarda. Retención configurable.";
    $("vision-badge").textContent = "SIN CENSURA";
    $("vision-badge").className = "chip subtle";
    const localVlm = loadedVision || {};
    const localName = (vlm.local && vlm.local.vision_model)
      || (localInstalled === false ? "No instalado" : "Sin modelo cargado");
    const localState = localVlm.state || (localInstalled === false ? "no instalado" : "descargado");
    $("vision-provider").value = vlm.provider_preference || "auto";
    $("vision-note").textContent = localInstalled === false
      ? `Local: ${localName} (${localState}). Para volver a usarlo, instálelo de nuevo desde LM Studio.`
      : `Local: ${localName} (${localState}) · Nube: ${vlm.cloud_model || "—"}${vlm.cloud_enabled ? "" : " · nube desactivada"}`;

    state.targetWave = Number(voice.audio_level || 0);
    if (voice.state === "idle" || voice.state === "follow_up") state.targetWave = Math.max(0.04, state.targetWave * .65);
    syncPreview();
  }

  function updateScreen(screen) {
    if (!screen) return;
    state.screen = screen;
    const monitors = screen.monitors || [];
    const select = $("monitor-select");
    const current = state.selectedMonitor;
    select.innerHTML = "";
    for (const monitor of monitors) {
      const option = document.createElement("option");
      option.value = String(monitor.index);
      option.textContent = `M${monitor.index} · ${monitor.width}×${monitor.height}${monitor.primary ? " · principal" : ""}`;
      select.appendChild(option);
    }
    if (current !== null && monitors.some((m) => m.index === current)) select.value = String(current);
    else if (monitors.length) {
      const primary = monitors.find((m) => m.primary) || monitors[0];
      state.selectedMonitor = primary.index;
      select.value = String(primary.index);
    }
    if (screen.events && screen.events.length) {
      state.events = mergeEvents(screen.events, state.events);
      renderEvents();
    }
  }

  function mergeEvents(incoming, existing) {
    const map = new Map();
    for (const event of incoming || []) map.set(event.id, event);
    for (const event of existing || []) map.set(event.id, event);
    return [...map.values()].sort((a, b) => b.ts - a.ts).slice(0, 80);
  }

  function renderEvents() {
    const list = $("event-list");
    list.innerHTML = "";
    const events = state.events.slice(0, 40);
    for (const event of events) {
      const li = document.createElement("li");
      const time = document.createElement("span");
      time.className = "event-time";
      time.textContent = fmtTime(event.ts);
      const body = document.createElement("div");
      body.className = "event-body";
      const title = document.createElement("strong");
      const dot = document.createElement("span");
      dot.className = `event-dot ${event.severity === "warning" ? "warn" : event.severity === "error" ? "error" : ""}`;
      title.appendChild(dot);
      title.appendChild(document.createTextNode(String(event.type || "evento").replaceAll(".", " · ")));
      const summary = document.createElement("span");
      summary.textContent = event.summary || "";
      body.appendChild(title);
      body.appendChild(summary);
      li.appendChild(time);
      li.appendChild(body);
      list.appendChild(li);
    }
    if (!events.length) {
      const li = document.createElement("li");
      li.innerHTML = '<span class="event-time">—</span><div class="event-body"><span>Sin eventos todavía, señor.</span></div>';
      list.appendChild(li);
    }
  }

  function renderActions(actions) {
    state.actions = actions || [];
    const container = $("actions-list");
    $("action-count").textContent = state.actions.length;
    if (!state.actions.length) {
      container.innerHTML = '<p class="muted">No hay acciones esperando aprobación, señor.</p>';
      return;
    }
    container.innerHTML = "";
    for (const action of state.actions) {
      const item = document.createElement("div");
      item.className = "action-item";
      const title = document.createElement("strong");
      title.textContent = `${action.action} · ${action.requested_by}`;
      const pre = document.createElement("pre");
      pre.textContent = JSON.stringify(action.params || {}, null, 2);
      const buttons = document.createElement("div");
      buttons.className = "action-buttons";
      const approve = document.createElement("button");
      approve.className = "btn small primary";
      approve.textContent = "Aprobar";
      approve.addEventListener("click", () => decideAction(action.id, true));
      const deny = document.createElement("button");
      deny.className = "btn small danger";
      deny.textContent = "Denegar";
      deny.addEventListener("click", () => decideAction(action.id, false));
      buttons.appendChild(approve);
      buttons.appendChild(deny);
      item.appendChild(title);
      item.appendChild(pre);
      item.appendChild(buttons);
      container.appendChild(item);
    }
  }

  async function decideAction(id, approve) {
    try {
      await api(`/api/actions/${encodeURIComponent(id)}/${approve ? "approve" : "deny"}`, { method: "POST" });
      toast(approve ? "Acción aprobada y ejecutada, señor." : "Acción denegada.");
      await Promise.all([refreshStatus(), refreshActions()]);
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function refreshActions() {
    try {
      const data = await api("/api/actions");
      renderActions(data.pending || []);
    } catch (error) {
      console.warn(error);
    }
  }

  async function refreshMouse() {
    try {
      const data = await api("/api/mouse/status");
      const toggle = $("toggle-mouse");
      if (toggle) toggle.checked = !!data.enabled;
    } catch (error) {
      console.warn(error);
    }
  }

  async function setMouse(enabled) {
    try {
      const result = await api("/api/mouse/enable", {
        method: "POST",
        body: JSON.stringify({ enabled, confirm: true }),
      });
      toast(enabled ? "Control de ratón activado." : "Control de ratón desactivado.");
      await refreshMouse();
      return result;
    } catch (error) {
      toast(error.message, true);
      await refreshMouse();
    }
  }

  const MISSION_LABELS = {
    proposed: "PROPUESTA",
    approved: "APROBADA",
    queued: "EN COLA",
    running: "EJECUTANDO",
    paused: "PAUSADA",
    blocked: "BLOQUEADA",
    completed: "COMPLETADA",
    failed: "FALLIDA",
    cancelled: "CANCELADA",
  };

  function missionChipClass(status) {
    if (status === "completed") return "chip ok";
    if (status === "blocked" || status === "failed") return "chip warn";
    return "chip subtle";
  }

  function missionButton(label, action, id, primary = false) {
    const button = document.createElement("button");
    button.className = `btn small ${primary ? "primary" : ""}`.trim();
    button.textContent = label;
    button.addEventListener("click", () => missionAction(id, action));
    return button;
  }

  function renderAutonomy() {
    const summary = state.autonomy || {};
    const missions = state.missions || [];
    const approvals = state.approvals || [];
    const agentStats = summary.agents || {};
    const memoryStats = summary.memory || {};
    const toolStats = summary.tools || {};

    $("mission-count").textContent = `${missions.length} ${missions.length === 1 ? "misión" : "misiones"}`;
    $("approval-count").textContent = `${approvals.length} ${approvals.length === 1 ? "aprobación" : "aprobaciones"}`;
    $("agent-count").textContent = agentStats.agents ?? "—";
    $("fact-count").textContent = memoryStats.facts ?? "—";
    $("tool-count").textContent = toolStats.tools ?? "—";

    const missionList = $("mission-list");
    missionList.innerHTML = "";
    if (!missions.length) {
      missionList.innerHTML = '<p class="muted">Sin misiones todavía, señor.</p>';
    } else {
      for (const mission of missions.slice(0, 12)) {
        const item = document.createElement("div");
        item.className = "mission-item";
        const top = document.createElement("div");
        top.className = "mission-top";
        const title = document.createElement("div");
        title.className = "mission-title";
        title.textContent = mission.title || mission.goal || "Misión";
        const chip = document.createElement("span");
        chip.className = missionChipClass(mission.status);
        chip.textContent = MISSION_LABELS[mission.status] || String(mission.status || "").toUpperCase();
        top.appendChild(title);
        top.appendChild(chip);
        const meta = document.createElement("div");
        meta.className = "mission-meta";
        meta.textContent = `Progreso ${mission.progress ?? 0}% · ${mission.completed_tasks ?? 0}/${mission.task_count ?? 0} tareas${mission.error ? ` · ${mission.error}` : ""}`;
        const actions = document.createElement("div");
        actions.className = "mission-actions";
        if (mission.status === "proposed") {
          actions.appendChild(missionButton("Aprobar", "approve", mission.id));
          actions.appendChild(missionButton("Ejecutar", "run", mission.id, true));
        } else if (mission.status === "approved" || mission.status === "queued") {
          actions.appendChild(missionButton("Ejecutar", "run", mission.id, true));
          actions.appendChild(missionButton("Pausar", "pause", mission.id));
          actions.appendChild(missionButton("Cancelar", "cancel", mission.id));
        } else if (mission.status === "running") {
          actions.appendChild(missionButton("Pausar", "pause", mission.id));
          actions.appendChild(missionButton("Cancelar", "cancel", mission.id));
        } else if (["paused", "blocked", "failed"].includes(mission.status)) {
          actions.appendChild(missionButton("Reanudar", "resume", mission.id, true));
          actions.appendChild(missionButton("Cancelar", "cancel", mission.id));
        }
        item.appendChild(top);
        item.appendChild(meta);
        if (actions.childElementCount) item.appendChild(actions);
        missionList.appendChild(item);
      }
    }

    const approvalList = $("approval-list");
    approvalList.innerHTML = "";
    if (!approvals.length) {
      approvalList.innerHTML = '<p class="muted">Nada pendiente.</p>';
    } else {
      for (const approval of approvals.slice(0, 8)) {
        const item = document.createElement("div");
        item.className = "approval-item";
        const title = document.createElement("strong");
        title.textContent = `${approval.tool} · ${approval.risk}`;
        const pre = document.createElement("pre");
        pre.textContent = JSON.stringify(approval.args || {}, null, 2);
        const buttons = document.createElement("div");
        buttons.className = "action-buttons";
        const approve = document.createElement("button");
        approve.className = "btn small primary";
        approve.textContent = "Aprobar";
        approve.addEventListener("click", () => decideApproval(approval.id, true));
        const deny = document.createElement("button");
        deny.className = "btn small danger";
        deny.textContent = "Denegar";
        deny.addEventListener("click", () => decideApproval(approval.id, false));
        buttons.appendChild(approve);
        buttons.appendChild(deny);
        item.appendChild(title);
        item.appendChild(pre);
        item.appendChild(buttons);
        approvalList.appendChild(item);
      }
    }
  }

  async function refreshAutonomy() {
    try {
      const [summary, missions, approvals, agents] = await Promise.all([
        api("/api/autonomy"),
        api("/api/missions"),
        api("/api/approvals"),
        api("/api/agents"),
      ]);
      state.autonomy = summary;
      state.missions = missions.missions || [];
      state.approvals = approvals.pending || [];
      state.agents = agents.agents || [];
      renderAutonomy();
    } catch (error) {
      console.warn(error);
    }
  }

  async function refreshResidency() {
    try {
      const data = await api("/api/models/residency");
      const used = Number(data.used_gb || 0);
      const budget = Number(data.budget_gb || 0);
      $("vram-state").textContent = `${used.toFixed(1)} / ${budget.toFixed(1)} GB`;
      $("vram-state").title = data.warning || "";
    } catch (error) {
      $("vram-state").textContent = "—";
    }
  }

  async function createMission(event) {
    event.preventDefault();
    const input = $("mission-goal");
    const goal = (input.value || "").trim();
    if (!goal) return;
    const button = event.submitter || event.target.querySelector("button[type=submit]");
    if (button) button.disabled = true;
    try {
      await api("/api/missions", {
        method: "POST",
        body: JSON.stringify({ goal, start: true }),
      });
      input.value = "";
      toast("Misión creada y en ejecución, señor.");
      await refreshAutonomy();
    } catch (error) {
      toast(error.message, true);
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function missionAction(id, action) {
    try {
      await api(`/api/missions/${encodeURIComponent(id)}/${action}`, { method: "POST" });
      toast(`Misión: ${action}.`);
      await refreshAutonomy();
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function decideApproval(id, approve) {
    try {
      await api(`/api/approvals/${encodeURIComponent(id)}/${approve ? "approve" : "deny"}`, { method: "POST" });
      toast(approve ? "Aprobación concedida." : "Aprobación denegada.");
      await refreshAutonomy();
    } catch (error) {
      toast(error.message, true);
    }
  }

  function previewStreamUrl(monitor) {
    return `/api/stream?monitor=${encodeURIComponent(monitor)}&token=${encodeURIComponent(TOKEN)}`;
  }

  function syncPreview() {
    const active = !!state.status?.observation?.active;
    if (!active || state.selectedMonitor === null || !state.visible) {
      stopPreview(active ? "Vista previa en pausa." : "La captura está en pausa, señor.");
      return;
    }
    startPreview();
  }

  function startPreview() {
    if (state.selectedMonitor === null) return;
    const url = previewStreamUrl(state.selectedMonitor);
    if (state.previewUrl === url) return;
    state.previewUrl = url;
    clearTimeout(state.previewRetry);
    const image = $("preview");
    image.classList.remove("visible");
    const empty = $("preview-empty");
    empty.classList.remove("hidden");
    empty.textContent = "Conectando con la visión del escritorio…";
    $("preview-frame").classList.add("connecting");
    image.src = url;
  }

  function stopPreview(message = "La captura está en pausa, señor.") {
    state.previewUrl = "";
    clearTimeout(state.previewRetry);
    const image = $("preview");
    if (image.getAttribute("src")) image.removeAttribute("src");
    image.classList.remove("visible");
    $("preview-frame").classList.remove("live", "connecting");
    const empty = $("preview-empty");
    empty.classList.remove("hidden");
    empty.textContent = message;
    $("frame-meta").textContent = "Sin fotograma";
    $("frame-time").textContent = "—";
  }

  function bindPreview() {
    const image = $("preview");
    image.addEventListener("load", () => {
      image.classList.add("visible");
      $("preview-empty").classList.add("hidden");
      $("preview-frame").classList.remove("connecting");
      $("preview-frame").classList.add("live");
      $("frame-meta").textContent = `EN DIRECTO · monitor ${state.selectedMonitor}`;
      $("frame-time").textContent = new Date().toLocaleTimeString("es-ES", { hour12: false });
    });
    image.addEventListener("error", () => {
      if (!state.previewUrl) return;
      image.classList.remove("visible");
      $("preview-frame").classList.remove("live");
      const empty = $("preview-empty");
      empty.classList.remove("hidden");
      empty.textContent = "Reconectando con la visión del escritorio…";
      state.previewUrl = "";
      clearTimeout(state.previewRetry);
      state.previewRetry = setTimeout(syncPreview, 2000);
    });
  }

  async function refreshStatus(force = false) {
    if (!force && state.ws && state.ws.readyState === WebSocket.OPEN) return;
    try {
      const status = await api("/api/status");
      updateStatus(status);
      $("connection-state").textContent = "CONECTADO · POLLING";
    } catch (_) {
      $("connection-state").textContent = "SIN CONEXIÓN";
      $("system-pill").classList.add("offline");
    }
  }

  async function refreshState() {
    try {
      const screen = await api("/api/state");
      updateScreen(screen);
      renderEvents();
      $("connection-state").textContent = "CONECTADO";
    } catch (error) {
      console.warn(error);
    }
  }

  function connectWebSocket() {
    if (state.ws && state.ws.readyState <= WebSocket.OPEN) return;
    const protocol = location.protocol === "https:" ? "wss" : "ws";
    const socket = new WebSocket(`${protocol}://${location.host}/ws?token=${encodeURIComponent(TOKEN)}`);
    state.ws = socket;
    socket.addEventListener("open", () => {
      $("connection-state").textContent = "CONECTADO · TIEMPO REAL";
      $("system-pill").classList.remove("offline");
    });
    socket.addEventListener("message", (message) => {
      try {
        const payload = JSON.parse(message.data);
        if (payload.type === "snapshot") {
          updateStatus(payload.status);
          updateScreen(payload.state);
          renderActions(payload.pending_actions || []);
          renderEvents();
        } else if (payload.type === "status") {
          updateStatus(payload.status);
          renderActions(payload.pending_actions || []);
        } else if (payload.type === "event") {
          state.events = mergeEvents([payload.event], state.events);
          renderEvents();
        }
      } catch (error) {
        console.warn("ws", error);
      }
    });
    socket.addEventListener("close", () => {
      $("connection-state").textContent = "RECONECTANDO…";
      $("system-pill").classList.add("offline");
      clearTimeout(state.wsRetry);
      state.wsRetry = setTimeout(connectWebSocket, 3000);
    });
    socket.addEventListener("error", () => {
      try { socket.close(); } catch (_) {}
    });
  }

  async function setObservation(pause) {
    try {
      await api(pause ? "/api/observation/stop" : "/api/observation/start", { method: "POST" });
      toast(pause ? "Observación pausada." : "Observación reanudada.");
      await Promise.all([refreshStatus(), refreshState()]);
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function loadInputDevices() {
    const select = $("mic-select");
    if (!select) return;
    try {
      const data = await api("/api/voice/input-devices");
      const devices = data.devices || [];
      const currentName = (data.microphone && data.microphone.name) || "";
      const previous = select.dataset.current || select.value;
      select.textContent = "";
      let selected = "";
      let matchedCurrent = "";
      devices.forEach((device) => {
        const option = document.createElement("option");
        option.value = device.value || device.name || "";
        const tags = [];
        if (device.current) tags.push("actual");
        if (device.exclusive) tags.push("exclusivo");
        option.textContent = `${device.name}${tags.length ? ` · ${tags.join(" · ")}` : ""}`;
        option.title = device.warning || device.hostapi || "";
        if (device.current) selected = option.value;
        if (
          currentName
          && (device.name === currentName || currentName.startsWith(device.name) || device.name.startsWith(currentName))
        ) {
          matchedCurrent = option.value;
        }
        select.appendChild(option);
      });
      if (!selected) selected = matchedCurrent || previous;
      if (!selected && devices.length) selected = devices[0].value || devices[0].name || "";
      select.value = selected;
      select.dataset.current = selected;
      select.disabled = !devices.length;
      const active = devices.find((device) => (device.value || device.name) === selected);
      select.title = (active && active.warning) || "";
    } catch (_) {
      select.disabled = true;
    }
  }

  async function selectInputDevice(event) {
    const select = event.target;
    const value = select.value;
    const previous = select.dataset.current || "";
    select.disabled = true;
    try {
      const result = await api("/api/voice/input-device", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ device: value }),
      });
      if (!result.ok) throw new Error(result.error || "No se pudo cambiar el micrófono");
      toast(`Micrófono: ${(result.device && result.device.name) || value}`);
      select.dataset.current = value;
      await loadInputDevices();
      await refreshStatus(true);
    } catch (error) {
      select.value = previous || value;
      toast(error.message, true);
    } finally {
      select.disabled = false;
    }
  }

  async function enableVoice() {
    const button = $("enable-voice");
    button.disabled = true;
    try {
      const result = await api("/api/voice/enable", { method: "POST" });
      toast(result.ok ? "Voz activada, señor." : (result.error || "No se pudo activar la voz."), !result.ok);
      await refreshStatus();
    } catch (error) {
      toast(error.message, true);
    } finally {
      button.disabled = false;
    }
  }

  async function toggleMute() {
    const muted = !!state.status?.voice?.muted;
    try {
      const result = await api("/api/voice/mute", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ muted: !muted }),
      });
      if (!result.ok) throw new Error(result.error || "No se pudo cambiar el micrófono");
      toast(!muted ? "Micrófono silenciado, señor." : "Micrófono activado, señor.");
      await refreshStatus();
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function manualListen() {
    try {
      toast("Le escucho, señor. Hable ahora.");
      const result = await api("/api/voice/listen", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ timeout: 15 }),
      });
      if (!result.ok) throw new Error(result.error || "No se detectó voz");
      toast(`Tú: ${result.text}`);
      await refreshStatus();
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function testVoice() {
    try {
      const result = await api("/api/voice/speak", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text: "A su servicio, señor. Los sistemas de voz están operativos.",
          wait: false,
        }),
      });
      if (!result.ok) throw new Error(result.error || "No se pudo reproducir la voz");
      toast("Reproduciendo prueba de voz, señor.");
      await refreshStatus();
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function analyzeScreen() {
    const button = $("analyze-screen");
    button.disabled = true;
    let seconds = 3;
    button.textContent = `Cambie de ventana… ${seconds}`;
    toast("Tiene tres segundos para poner delante la ventana que desea analizar, señor.");
    while (seconds > 1) {
      await new Promise((resolve) => setTimeout(resolve, 1000));
      seconds -= 1;
      button.textContent = `Cambie de ventana… ${seconds}`;
    }
    await new Promise((resolve) => setTimeout(resolve, 1000));
    button.textContent = "Analizando…";
    try {
      const result = await api("/api/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: "Describa el estado actual de la pantalla, errores visibles y la aplicación activa." }),
      });
      if (result.text) toast(result.text.slice(0, 700));
      else toast(result.error || "El VLM no devolvió análisis", true);
    } catch (error) {
      toast(error.message, true);
    } finally {
      button.disabled = false;
      button.textContent = "Analizar pantalla";
    }
  }

  async function patchPrivacy(payload) {
    try {
      await api("/api/privacy", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      toast("Protocolo de privacidad actualizado, señor.");
      await refreshStatus();
    } catch (error) {
      toast(error.message, true);
      await refreshStatus();
    }
  }

  async function patchVision(payload) {
    try {
      await api("/api/vision", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      toast("Proveedor de visión actualizado, señor.");
      await refreshStatus(true);
    } catch (error) {
      toast(error.message, true);
      await refreshStatus(true);
    }
  }

  async function loadLocalVision() {
    const button = $("vision-load");
    button.disabled = true;
    button.textContent = "Cargando…";
    try {
      await api("/api/vision", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ provider: "local" }),
      });
      toast("Modelo local cargado y seleccionado, señor.");
      await refreshStatus(true);
    } catch (error) {
      toast(error.message, true);
      await refreshStatus(true);
    } finally {
      button.disabled = false;
      button.textContent = "Cargar VLM local";
    }
  }

  async function unloadLocalVision() {
    const button = $("vision-unload");
    button.disabled = true;
    button.textContent = "Descargando…";
    try {
      const result = await api("/api/vision/local/unload", { method: "POST" });
      toast(result.ok ? "Modelo local descargado; VRAM liberada." : (result.error || result.unload?.error || "No se pudo descargar el modelo local"), !result.ok);
      await refreshStatus(true);
    } catch (error) {
      toast(error.message, true);
    } finally {
      button.disabled = false;
      button.textContent = "Descargar VLM local";
    }
  }

  async function removeLocalVision() {
    const button = $("vision-remove");
    const local = state.status?.vlm?.local || {};
    const model = local.vision_model || local.configured_model || "VLM local";
    const size = Number(local.installed_size_bytes || 0);
    const sizeText = size ? ` Se liberarán aproximadamente ${fmtBytes(size)}.` : "";
    if (!confirm(`¿Eliminar ${model} de LM Studio? Esto descarga sus instancias y borra los archivos del modelo de este equipo. No se puede deshacer desde JARVIS.${sizeText}`)) return;
    button.disabled = true;
    button.textContent = "Eliminando…";
    try {
      const result = await api("/api/vision/local/remove", { method: "POST" });
      if (!result.ok) throw new Error(result.error || result.remove?.error || "No se pudo eliminar el VLM local");
      const removedBytes = Number(result.remove?.freed_bytes || 0);
      toast(result.remove?.already_removed
        ? "El VLM ya no estaba instalado."
        : `VLM eliminado del equipo${removedBytes ? ` · ${fmtBytes(removedBytes)} liberados` : ""}.`);
      await refreshStatus(true);
    } catch (error) {
      toast(error.message, true);
      await refreshStatus(true);
    } finally {
      button.disabled = false;
      button.textContent = "Eliminar VLM del equipo";
    }
  }

  async function stopSpeaking() {
    try {
      const result = await api("/api/voice/stop", { method: "POST" });
      toast(result.stopped ? "Le escucho, señor." : "La voz ya estaba en silencio.");
      await refreshStatus();
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function cleanupNow() {
    const button = $("cleanup-now");
    button.disabled = true;
    try {
      const result = await api("/api/maintenance/cleanup", { method: "POST" });
      const cleaned = (result.cleaned || []).join(", ");
      toast(cleaned ? `Memoria liberada: ${cleaned}.` : "No había modelos que liberar.");
      await refreshStatus();
    } catch (error) {
      toast(error.message, true);
    } finally {
      button.disabled = false;
    }
  }

  async function loadModels() {
    const select = $("chat-model-select");
    if (!select) return;
    try {
      const data = await api("/api/models");
      const chat = data.chat || {};
      state.chatOptions = chat.options || [];
      select.innerHTML = "";
      for (const option of state.chatOptions) {
        const item = document.createElement("option");
        item.value = option.id;
        const price = option.free ? "FREE" : `$${Number(option.input).toFixed(2)} / $${Number(option.output).toFixed(2)}`;
        item.textContent = `${option.label} · ${price}`;
        item.disabled = option.verified === false;
        if (option.verified === false) item.textContent += " · no disponible";
        if (option.recommended) item.textContent += " · recomendado";
        select.appendChild(item);
      }
      if (chat.current) select.value = chat.current;
      const current = state.chatOptions.find((option) => option.id === chat.current);
      $("chat-model-note").textContent = current
        ? `${current.free ? "FREE" : "De pago"} · ${current.note || "se mide al aplicar"}`
        : "Free por defecto; se mide al aplicar.";
    } catch (error) {
      console.warn("modelos", error);
    }
  }

  async function applyChatModel() {
    const select = $("chat-model-select");
    const button = $("apply-chat-model");
    if (!select || !select.value) return;
    button.disabled = true;
    select.disabled = true;
    const note = $("chat-model-note");
    const previousNote = note.textContent;
    note.textContent = "Midiendo el modelo antes de activarlo…";
    try {
      const result = await api("/api/models/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model: select.value }),
      });
      toast(result.changed
        ? `Modelo activo: ${result.model} (${result.latency_ms} ms).`
        : "Ese modelo ya estaba activo.");
      await refreshStatus();
      await loadModels();
    } catch (error) {
      toast(error.message, true);
      note.textContent = previousNote;
      await loadModels();
    } finally {
      button.disabled = false;
      select.disabled = false;
    }
  }

  async function refreshProviders() {
    try {
      const data = await api("/api/providers");
      renderProviderList(data.providers || []);
    } catch (error) {
      console.warn("providers", error);
    }
  }

  function providerEndpoint(provider, suffix) {
    return provider.custom
      ? `/api/providers/custom/${encodeURIComponent(provider.id)}/${suffix}`
      : `/api/providers/${encodeURIComponent(provider.id)}/${suffix}`;
  }

  function renderProviderList(providers) {
    const container = $("provider-list");
    if (!container) return;
    container.innerHTML = "";
    if (!providers.length) return;
    for (const provider of providers) {
      const item = document.createElement("div");
      item.className = "provider-item";
      const top = document.createElement("div");
      top.className = "provider-item-top";
      const name = document.createElement("strong");
      name.textContent = provider.label || provider.id;
      const status = document.createElement("span");
      status.className = `chip ${provider.current ? "ok" : provider.key_configured ? "subtle" : "warn"}`;
      status.textContent = provider.current ? "EN USO" : provider.key_configured ? "GUARDADA" : "SIN KEY";
      top.appendChild(name);
      top.appendChild(status);
      const meta = document.createElement("small");
      meta.textContent = `${provider.model || "sin modelo"}${provider.key_masked ? ` · ${provider.key_masked}` : ""}`;
      const actions = document.createElement("div");
      actions.className = "provider-actions";
      if (provider.key_configured) {
        const use = document.createElement("button");
        use.className = "btn small primary";
        use.textContent = "Usar";
        use.addEventListener("click", () => useProvider(provider));
        const test = document.createElement("button");
        test.className = "btn small";
        test.textContent = "Probar";
        test.addEventListener("click", () => testProvider(provider));
        actions.appendChild(use);
        actions.appendChild(test);
      }
      if (provider.custom) {
        const del = document.createElement("button");
        del.className = "btn small danger";
        del.textContent = "Eliminar";
        del.addEventListener("click", () => deleteProvider(provider));
        actions.appendChild(del);
      }
      item.appendChild(top);
      item.appendChild(meta);
      if (actions.childElementCount) item.appendChild(actions);
      container.appendChild(item);
    }
  }

  async function detectProvider() {
    const key = $("api-key").value.trim();
    const base = $("api-base").value.trim();
    const model = $("api-model").value.trim();
    if (!key && !base) {
      toast("Pega una API key o una URL base.", true);
      return;
    }
    const note = $("api-note");
    note.textContent = "Reconociendo el proveedor…";
    try {
      const result = await api("/api/providers/detect", {
        method: "POST",
        body: JSON.stringify({ api_key: key, base_url: base, model }),
      });
      $("api-label").value = result.label || "";
      $("api-base").value = result.base_url || "";
      $("api-model").value = result.model || "";
      $("api-protocol").value = result.protocol || "openai";
      note.textContent = result.detected
        ? `${result.label} · ${result.model} · ${result.note}`
        : result.note;
    } catch (error) {
      note.textContent = error.message;
      toast(error.message, true);
    }
  }

  async function saveProvider() {
    const key = $("api-key").value.trim();
    const label = $("api-label").value.trim();
    const base = $("api-base").value.trim();
    const model = $("api-model").value.trim();
    const protocol = $("api-protocol").value || "openai";
    if (!key || !base || !model) {
      toast("Completa key, URL y modelo (o pulsa Detectar).", true);
      return;
    }
    try {
      await api("/api/providers/custom", {
        method: "POST",
        body: JSON.stringify({
          api_key: key,
          label: label || "API de IA",
          protocol,
          base_url: base,
          model,
        }),
      });
      clearProviderForm();
      toast("API guardada y activada.");
      await Promise.all([refreshProviders(), refreshStatus(), loadModels()]);
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function testProvider(provider) {
    const note = $("api-note");
    note.textContent = `Probando ${provider.label || provider.id}…`;
    try {
      const result = await api(providerEndpoint(provider, "test"), { method: "POST" });
      note.textContent = result.ok
        ? `OK · ${result.model} · ${result.latency_ms} ms · ${result.text}`
        : `Error: ${result.error}`;
      toast(result.ok ? "Proveedor operativo." : "El proveedor no respondió.", !result.ok);
    } catch (error) {
      note.textContent = error.message;
      toast(error.message, true);
    }
  }

  async function useProvider(provider) {
    try {
      await api(providerEndpoint(provider, "use"), {
        method: "POST",
        body: JSON.stringify({ model: provider.model || "" }),
      });
      toast(`Proveedor activo: ${provider.label || provider.id}.`);
      await Promise.all([refreshProviders(), refreshStatus(), loadModels()]);
    } catch (error) {
      toast(error.message, true);
    }
  }

  async function deleteProvider(provider) {
    if (!confirm(`¿Eliminar ${provider.label || provider.id} y su API key local?`)) return;
    try {
      await api(`/api/providers/custom/${encodeURIComponent(provider.id)}`, { method: "DELETE" });
      toast("Proveedor eliminado.");
      await refreshProviders();
    } catch (error) {
      toast(error.message, true);
    }
  }

  function clearProviderForm() {
    $("api-key").value = "";
    $("api-label").value = "";
    $("api-base").value = "";
    $("api-model").value = "";
    $("api-protocol").value = "openai";
    $("api-note").textContent =
      "Pega la key y pulsa Detectar: reconoce Gemini, OpenAI, OpenRouter, Groq, xAI, NVIDIA, Anthropic, HuggingFace y APIs compatibles.";
  }

  function stopAll() {
    if (!confirm("¿Detener JARVIS por completo? Se cerrarán micrófono, captura y servidor local.")) return;
    fetch("/api/system/stop", { method: "POST", headers: authHeaders() }).catch(() => {});
    toast("JARVIS se está deteniendo, señor.");
    setTimeout(() => { $("connection-state").textContent = "DETENIDO"; }, 900);
  }

  function bind() {
    $("toggle-observation").addEventListener("click", () => setObservation(!!state.status?.observation?.active));
    $("toggle-mute").addEventListener("click", toggleMute);
    $("mic-select").addEventListener("change", selectInputDevice);
    $("mic-select").addEventListener("focus", () => { loadInputDevices(); });
    $("enable-voice").addEventListener("click", enableVoice);
    $("mic-orb").addEventListener("click", toggleMute);
    $("manual-listen").addEventListener("click", manualListen);
    $("test-voice").addEventListener("click", testVoice);
    $("analyze-screen").addEventListener("click", analyzeScreen);
    $("cleanup-now").addEventListener("click", cleanupNow);
    $("apply-chat-model").addEventListener("click", applyChatModel);
    $("api-save").addEventListener("click", saveProvider);
    $("api-detect").addEventListener("click", detectProvider);
    $("api-clear").addEventListener("click", clearProviderForm);
    $("api-key").addEventListener("paste", () => setTimeout(detectProvider, 80));
    $("mission-form").addEventListener("submit", createMission);
    $("stop-all").addEventListener("click", stopAll);
    $("stop-all-2").addEventListener("click", stopAll);
    $("nav-stop").addEventListener("click", stopAll);
    $("voice-focus-stop").addEventListener("click", stopSpeaking);
    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || !document.body.classList.contains("speaking")) return;
      const tag = (event.target && event.target.tagName) || "";
      if (["INPUT", "SELECT", "TEXTAREA"].includes(tag)) return;
      stopSpeaking();
    });
    $("monitor-select").addEventListener("change", (event) => {
      state.selectedMonitor = Number(event.target.value);
      state.previewUrl = "";
      syncPreview();
    });
    $("toggle-cloud").addEventListener("change", (event) => {
      const enabled = event.target.checked;
      if (enabled && !confirm("Esto autoriza enviar capturas puntuales al VLM de OpenCode en la nube. ¿Continuar?")) {
        event.target.checked = false;
        return;
      }
      patchPrivacy({ cloud_images: enabled, confirm: enabled });
    });
    $("toggle-actions").addEventListener("change", (event) => {
      const enabled = event.target.checked;
      if (enabled && !confirm("Esto permite ejecutar acciones de ratón/teclado y abrir apps. ¿Continuar?")) {
        event.target.checked = false;
        return;
      }
      patchPrivacy({ allow_desktop_actions: enabled, confirm: enabled });
    });
    $("toggle-mouse").addEventListener("change", (event) => {
      const enabled = event.target.checked;
      if (enabled && !confirm("JARVIS podrá mover el cursor por su cuenta. Se detiene si agarras el ratón. ¿Activar?")) {
        event.target.checked = false;
        return;
      }
      setMouse(enabled);
    });
    $("retention-days").addEventListener("change", (event) => {
      const days = Math.max(1, Math.min(365, Number(event.target.value) || 2));
      patchPrivacy({ retention_days: days });
    });
    $("vision-provider").addEventListener("change", (event) => {
      const provider = event.target.value;
      if (provider === "local") toast("Cargando modelo local si no está cargado…");
      patchVision({ provider });
    });
    $("vision-load").addEventListener("click", loadLocalVision);
    $("vision-unload").addEventListener("click", unloadLocalVision);
    $("vision-remove").addEventListener("click", removeLocalVision);
    for (const button of document.querySelectorAll(".nav-item[data-target]")) {
      button.addEventListener("click", () => {
        document.querySelectorAll(".nav-item").forEach((item) => item.classList.remove("active"));
        button.classList.add("active");
        const target = $(button.dataset.target);
        if (target) target.scrollIntoView({ behavior: REDUCED ? "auto" : "smooth", block: "start" });
      });
    }
    window.addEventListener("beforeunload", () => {
      if (state.ws) state.ws.close();
    });
  }

  function clock() {
    const now = new Date();
    $("top-clock").textContent = now.toLocaleTimeString("es-ES", { hour12: false });
    $("top-date").textContent = now.toLocaleDateString("es-ES", { weekday: "short", day: "2-digit", month: "short", year: "numeric" }).toUpperCase();
    if (state.previewUrl) $("frame-time").textContent = now.toLocaleTimeString("es-ES", { hour12: false });
  }

  function setupParticles() {
    const canvas = $("particles");
    if (!canvas || REDUCED) return;
    const ctx = canvas.getContext("2d");
    let width = 0, height = 0, dots = [];
    const resize = () => {
      const dpr = Math.min(devicePixelRatio || 1, 2);
      width = canvas.clientWidth; height = canvas.clientHeight;
      canvas.width = width * dpr; canvas.height = height * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      dots = Array.from({ length: Math.min(42, Math.floor(width / 34)) }, () => ({
        x: Math.random() * width, y: Math.random() * height,
        vx: (Math.random() - .5) * .16, vy: (Math.random() - .5) * .16,
        r: Math.random() * 1.3 + .3, a: Math.random() * .35 + .08,
      }));
    };
    resize();
    window.addEventListener("resize", resize);
    let lastDraw = 0;
    const draw = (timestamp = 0) => {
      requestAnimationFrame(draw);
      if (timestamp - lastDraw < 33) return;
      lastDraw = timestamp;
      if (!state.visible) return;
      ctx.clearRect(0, 0, width, height);
      for (const dot of dots) {
        dot.x += dot.vx; dot.y += dot.vy;
        if (dot.x < 0) dot.x = width; if (dot.x > width) dot.x = 0;
        if (dot.y < 0) dot.y = height; if (dot.y > height) dot.y = 0;
        ctx.beginPath();
        ctx.arc(dot.x, dot.y, dot.r, 0, Math.PI * 2);
        ctx.fillStyle = `rgba(77,226,255,${dot.a})`;
        ctx.fill();
      }
      requestAnimationFrame(draw);
    };
    draw();
  }

  function setupWaveform() {
    const canvases = [$("waveform"), $("focus-waveform")].filter(Boolean);
    if (!canvases.length) return;
    const contexts = new Map(canvases.map((canvas) => [canvas.id, canvas.getContext("2d")]));
    let t = 0;
    let lastDraw = 0;
    const draw = (timestamp = 0) => {
      requestAnimationFrame(draw);
      if (timestamp - lastDraw < 33) return;
      lastDraw = timestamp;
      state.wave += (state.targetWave - state.wave) * .18;
      const speaking = state.status?.voice?.state === "speaking";
      const level = speaking
        ? .34 + Math.sin(t * .07) * .1 + Math.sin(t * .19) * .07
        : state.wave;
      const clamped = Math.max(0, Math.min(1, level));
      document.documentElement.style.setProperty("--voice-level", clamped.toFixed(3));
      for (const canvas of canvases) {
        if (canvas.id === "focus-waveform" && !document.body.classList.contains("speaking")) continue;
        const ctx = contexts.get(canvas.id);
        const dpr = Math.min(devicePixelRatio || 1, 2);
        const w = canvas.clientWidth, h = canvas.clientHeight;
        if (!w || !h) continue;
        if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
          canvas.width = w * dpr; canvas.height = h * dpr;
          ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        }
        ctx.clearRect(0, 0, w, h);
        const bars = Math.max(20, Math.floor(w / 3));
        for (let i = 0; i < bars; i++) {
          const n = Math.sin(i * .55 + t * .08) * .5 + .5;
          const n2 = Math.sin(i * 1.7 - t * .12) * .5 + .5;
          const amp = (speaking ? .22 + clamped * .7 : .05 + clamped * .8) * (.28 + n * .72) * (.6 + n2 * .4);
          const bh = Math.max(1.4, amp * h * .9);
          const x = i * (w / bars);
          ctx.fillStyle = speaking ? `rgba(77,255,184,${.25 + amp * .7})` : `rgba(77,226,255,${.22 + amp * .65})`;
          ctx.fillRect(x, (h - bh) / 2, Math.max(1, (w / bars) * .48), bh);
        }
      }
      t += 1;
      requestAnimationFrame(draw);
    };
    draw();
  }

  async function init() {
    const skipBoot = new URLSearchParams(location.search).get("noboot") === "1" || REDUCED;
    if (skipBoot) document.body.classList.add("booted");
    else setTimeout(() => document.body.classList.add("booted"), 750);
    bind();
    bindPreview();
    clock();
    setInterval(clock, 1000);
    setupParticles();
    setupWaveform();
    document.addEventListener("visibilitychange", () => {
      state.visible = !document.hidden;
      if (state.visible) syncPreview();
      else stopPreview("Vista previa pausada en segundo plano.");
    });
    connectWebSocket();
    await refreshState();
    await Promise.all([refreshStatus(), refreshActions(), loadModels(), refreshProviders(), refreshAutonomy(), refreshResidency(), refreshMouse(), loadInputDevices()]);
    setInterval(() => {
      if (!state.ws || state.ws.readyState !== WebSocket.OPEN) {
        refreshStatus();
        refreshState();
      }
      refreshActions();
      refreshAutonomy();
      refreshMouse();
    }, 5000);
    setInterval(refreshResidency, 30000);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
