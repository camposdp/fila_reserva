const state = {
  ws: null,
  running: false,
  queueChart: null,
  flowChart: null,
  particles: new Map(),
  lastSnapshot: null,
  tablePositions: new Map(),
  animationHandle: null,
};

const ui = {};

function $(id) {
  return document.getElementById(id);
}

function num(v, digits = 2) {
  if (typeof v !== "number" || Number.isNaN(v)) return "0";
  return v.toFixed(digits);
}

function parseJSONField(id, fallback = []) {
  const raw = $(id).value.trim();
  if (!raw) return fallback;
  return JSON.parse(raw);
}

function setInput(id, value) {
  const el = $(id);
  if (el.type === "checkbox") {
    el.checked = !!value;
    return;
  }
  el.value = value ?? "";
}

async function loadDefaultConfig() {
  const res = await fetch("/api/default-config");
  if (!res.ok) throw new Error(`Falha ao carregar configuração padrão (${res.status})`);
  return await res.json();
}

function fillForm(config) {
  setInput("open_time", config.open_time);
  setInput("close_time", config.close_time);
  setInput("seed", config.seed);
  setInput("snapshot_interval_minutes", config.snapshot_interval_minutes);

  setInput("arrival_model", config.arrival.model);
  setInput("arrival_step_minutes", config.arrival.step_minutes);
  setInput("piecewise_rates", JSON.stringify(config.arrival.piecewise_rates, null, 2));
  setInput("double_peak_base_rate", config.arrival.double_peak_base_rate);
  setInput("double_peaks", JSON.stringify(config.arrival.double_peaks, null, 2));
  setInput("multiplier_model", config.arrival.multiplier_model);
  setInput("sinusoidal_amplitude", config.arrival.sinusoidal_amplitude);
  setInput("sinusoidal_period_minutes", config.arrival.sinusoidal_period_minutes);
  setInput("sinusoidal_phase_minutes", config.arrival.sinusoidal_phase_minutes);
  setInput("random_walk_sigma", config.arrival.random_walk_sigma);
  setInput("random_walk_mean_reversion", config.arrival.random_walk_mean_reversion);

  setInput("reservation_probability", JSON.stringify(config.reservation_probability, null, 2));
  setInput("reservation_priority", config.reservation_priority);
  setInput("max_wait_walkin_minutes", config.max_wait_walkin_minutes);
  setInput("max_wait_reserved_minutes", config.max_wait_reserved_minutes);

  setInput("group_size_distribution", JSON.stringify(config.group_size_distribution, null, 2));
  setInput("tables", JSON.stringify(config.tables, null, 2));

  setInput("buffet_stations", config.buffet.stations);
  setInput("buffet_service_time_minutes", config.buffet.service_time_minutes);
  setInput("buffet_service_time_jitter_minutes", config.buffet.service_time_jitter_minutes);

  setInput("dining_model", config.dining_time.model);
  setInput("dining_min_minutes", config.dining_time.min_minutes);
  setInput("dining_mode_minutes", config.dining_time.mode_minutes);
  setInput("dining_max_minutes", config.dining_time.max_minutes);
  setInput("lognormal_mean_minutes", config.dining_time.lognormal_mean_minutes);
  setInput("lognormal_sigma", config.dining_time.lognormal_sigma);
  setInput("gamma_shape", config.dining_time.gamma_shape);
  setInput("gamma_scale_minutes", config.dining_time.gamma_scale_minutes);
}

function buildConfigFromForm() {
  return {
    open_time: $("open_time").value,
    close_time: $("close_time").value,
    seed: Number($("seed").value),
    snapshot_interval_minutes: Number($("snapshot_interval_minutes").value),
    arrival: {
      model: $("arrival_model").value,
      step_minutes: Number($("arrival_step_minutes").value),
      piecewise_rates: parseJSONField("piecewise_rates", []),
      double_peak_base_rate: Number($("double_peak_base_rate").value),
      double_peaks: parseJSONField("double_peaks", []),
      multiplier_model: $("multiplier_model").value,
      sinusoidal_amplitude: Number($("sinusoidal_amplitude").value),
      sinusoidal_period_minutes: Number($("sinusoidal_period_minutes").value),
      sinusoidal_phase_minutes: Number($("sinusoidal_phase_minutes").value),
      random_walk_sigma: Number($("random_walk_sigma").value),
      random_walk_mean_reversion: Number($("random_walk_mean_reversion").value),
    },
    reservation_probability: parseJSONField("reservation_probability", []),
    reservation_priority: $("reservation_priority").checked,
    max_wait_walkin_minutes: Number($("max_wait_walkin_minutes").value),
    max_wait_reserved_minutes: Number($("max_wait_reserved_minutes").value),
    group_size_distribution: parseJSONField("group_size_distribution", []),
    tables: parseJSONField("tables", []),
    buffet: {
      stations: Number($("buffet_stations").value),
      service_time_minutes: Number($("buffet_service_time_minutes").value),
      service_time_jitter_minutes: Number($("buffet_service_time_jitter_minutes").value),
    },
    dining_time: {
      model: $("dining_model").value,
      min_minutes: Number($("dining_min_minutes").value),
      mode_minutes: Number($("dining_mode_minutes").value),
      max_minutes: Number($("dining_max_minutes").value),
      lognormal_mean_minutes: Number($("lognormal_mean_minutes").value),
      lognormal_sigma: Number($("lognormal_sigma").value),
      gamma_shape: Number($("gamma_shape").value),
      gamma_scale_minutes: Number($("gamma_scale_minutes").value),
    },
  };
}

function makeQueueChart() {
  const ctx = $("queue-chart").getContext("2d");
  return new Chart(ctx, {
    type: "line",
    data: {
      labels: [],
      datasets: [
        {
          label: "Fila de Mesa",
          data: [],
          borderColor: "#0d706f",
          backgroundColor: "#0d706f33",
          borderWidth: 2,
          pointRadius: 0,
          tension: 0.25,
        },
        {
          label: "Fila do Buffet",
          data: [],
          borderColor: "#ef6b2f",
          backgroundColor: "#ef6b2f33",
          borderWidth: 2,
          pointRadius: 0,
          tension: 0.25,
        },
      ],
    },
    options: {
      animation: false,
      responsive: true,
      maintainAspectRatio: false,
      scales: {
        x: { ticks: { maxTicksLimit: 8 } },
        y: { beginAtZero: true },
      },
    },
  });
}

function makeFlowChart() {
  const ctx = $("flow-chart").getContext("2d");
  return new Chart(ctx, {
    type: "line",
    data: {
      labels: [],
      datasets: [
        {
          label: "Atendidos (acum.)",
          data: [],
          borderColor: "#246f3a",
          pointRadius: 0,
          borderWidth: 2,
          tension: 0.15,
        },
        {
          label: "Desistiram (acum.)",
          data: [],
          borderColor: "#ad2f2f",
          pointRadius: 0,
          borderWidth: 2,
          tension: 0.15,
        },
        {
          label: "Mesas ocupadas",
          data: [],
          borderColor: "#2b4d89",
          pointRadius: 0,
          borderWidth: 2,
          tension: 0.15,
        },
      ],
    },
    options: {
      animation: false,
      responsive: true,
      maintainAspectRatio: false,
      scales: {
        x: { ticks: { maxTicksLimit: 8 } },
        y: { beginAtZero: true },
      },
    },
  });
}

function resetCharts() {
  for (const chart of [state.queueChart, state.flowChart]) {
    chart.data.labels = [];
    chart.data.datasets.forEach((d) => {
      d.data = [];
    });
    chart.update("none");
  }
}

function appendCharts(snapshot) {
  const c = snapshot.counts;
  const label = snapshot.clock;
  state.queueChart.data.labels.push(label);
  state.queueChart.data.datasets[0].data.push(c.table_queue);
  state.queueChart.data.datasets[1].data.push(c.buffet_queue);

  state.flowChart.data.labels.push(label);
  state.flowChart.data.datasets[0].data.push(c.served_cumulative);
  state.flowChart.data.datasets[1].data.push(c.left_cumulative);
  state.flowChart.data.datasets[2].data.push(snapshot.tables.occupied);

  const maxPoints = 300;
  for (const chart of [state.queueChart, state.flowChart]) {
    if (chart.data.labels.length > maxPoints) {
      chart.data.labels.shift();
      chart.data.datasets.forEach((d) => d.data.shift());
    }
    chart.update("none");
  }
}

function setStatus(snapshot) {
  $("clock").textContent = snapshot.clock;
  $("table_queue").textContent = String(snapshot.counts.table_queue);
  $("buffet_queue").textContent = String(snapshot.counts.buffet_queue);
  $("table_occ").textContent = `${snapshot.tables.occupied}/${snapshot.tables.total}`;
}

function hashNoise(id) {
  const n = Math.sin(id * 12.9898) * 43758.5453;
  return n - Math.floor(n);
}

function toTargetPosition(party, snapshot) {
  const base = {
    waiting_table: { x: 190, y: 185, rX: 70, rY: 80 },
    buffet_queue: { x: 420, y: 195, rX: 75, rY: 90 },
    buffet_service: { x: 545, y: 130, rX: 42, rY: 42 },
    eating: { x: 760, y: 180, rX: 110, rY: 130 },
  };
  const z = base[party.state] ?? base.waiting_table;
  const nx = hashNoise(party.id + 3);
  const ny = hashNoise(party.id + 29);
  let x = z.x + (nx - 0.5) * 2 * z.rX;
  let y = z.y + (ny - 0.5) * 2 * z.rY;
  if (party.state === "eating" && party.table_id && state.tablePositions.has(party.table_id)) {
    const t = state.tablePositions.get(party.table_id);
    x = t.x + (nx - 0.5) * 10;
    y = t.y + (ny - 0.5) * 10;
  }
  return { x, y };
}

function updateTablePositions(tables) {
  state.tablePositions.clear();
  const cols = 6;
  const startX = 655;
  const startY = 55;
  const gapX = 42;
  const gapY = 50;
  tables.forEach((t, idx) => {
    const col = idx % cols;
    const row = Math.floor(idx / cols);
    state.tablePositions.set(t.id, {
      x: startX + col * gapX,
      y: startY + row * gapY,
      capacity: t.capacity,
      occupied: t.occupied,
    });
  });
}

function updateParticles(snapshot) {
  updateTablePositions(snapshot.tables.items || []);
  const activeIds = new Set();

  (snapshot.active_parties || []).forEach((party) => {
    activeIds.add(party.id);
    const tgt = toTargetPosition(party, snapshot);
    if (!state.particles.has(party.id)) {
      state.particles.set(party.id, {
        id: party.id,
        x: 55 + hashNoise(party.id) * 20,
        y: 170 + hashNoise(party.id + 7) * 60,
        tx: tgt.x,
        ty: tgt.y,
        size: party.size,
        state: party.state,
        reserved: party.reserved,
      });
      return;
    }
    const p = state.particles.get(party.id);
    p.tx = tgt.x;
    p.ty = tgt.y;
    p.state = party.state;
    p.size = party.size;
    p.reserved = party.reserved;
  });

  for (const [id] of state.particles.entries()) {
    if (!activeIds.has(id)) state.particles.delete(id);
  }
}

function drawCanvas() {
  const canvas = $("sim-canvas");
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;

  ctx.clearRect(0, 0, w, h);

  const zones = [
    { x: 18, y: 28, width: 150, height: 300, title: "Entrada", fill: "#ffe5c8" },
    { x: 170, y: 28, width: 220, height: 300, title: "Fila de Mesa", fill: "#fff0d2" },
    { x: 395, y: 28, width: 220, height: 300, title: "Buffet", fill: "#e2f4f2" },
    { x: 620, y: 28, width: 282, height: 300, title: "Salão", fill: "#e9f0ff" },
  ];

  zones.forEach((z) => {
    ctx.fillStyle = z.fill;
    ctx.strokeStyle = "#b7ccd3";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.roundRect(z.x, z.y, z.width, z.height, 14);
    ctx.fill();
    ctx.stroke();
    ctx.fillStyle = "#23414b";
    ctx.font = "600 14px Space Grotesk";
    ctx.fillText(z.title, z.x + 10, z.y + 20);
  });

  ctx.fillStyle = "#32535d";
  ctx.font = "500 12px IBM Plex Sans";
  ctx.fillText("Setas implícitas: Entrada -> Mesa -> Buffet -> Salão", 24, 350);

  for (const [tid, t] of state.tablePositions.entries()) {
    ctx.beginPath();
    ctx.arc(t.x, t.y, 14, 0, Math.PI * 2);
    ctx.fillStyle = t.occupied ? "#2b4d89" : "#d8e2f2";
    ctx.fill();
    ctx.strokeStyle = "#8aa0c7";
    ctx.stroke();
    ctx.fillStyle = t.occupied ? "#fff" : "#32506d";
    ctx.font = "600 9px IBM Plex Sans";
    ctx.textAlign = "center";
    ctx.fillText(String(t.capacity), t.x, t.y + 3);
    ctx.textAlign = "start";
    void tid;
  }

  state.particles.forEach((p) => {
    p.x += (p.tx - p.x) * 0.2;
    p.y += (p.ty - p.y) * 0.2;
    const radius = 4 + Math.min(p.size, 8);
    ctx.beginPath();
    ctx.arc(p.x, p.y, radius, 0, Math.PI * 2);
    ctx.fillStyle = p.reserved ? "#0d706f" : "#ef6b2f";
    ctx.globalAlpha = p.reserved ? 0.95 : 0.85;
    ctx.fill();
    ctx.globalAlpha = 1;
    ctx.strokeStyle = "#16343d";
    ctx.lineWidth = 1;
    ctx.stroke();
  });

  state.animationHandle = requestAnimationFrame(drawCanvas);
}

function reportToText(report) {
  const s = report.summary;
  if (!s) return JSON.stringify(report, null, 2);
  const r = report.segments?.reserved || {};
  const w = report.segments?.walkin || {};
  const util = report.table_utilization_by_capacity || [];

  const utilRows = util
    .map(
      (u) =>
        `- Mesa ${u.capacity} lugares: util=${num(u.utilization * 100, 1)}% (qtd ${num(u.count, 0)})`,
    )
    .join("\n");

  return [
    `Chegadas (grupos): ${s.arrivals_parties}`,
    `Atendidos (grupos): ${s.served_parties}`,
    `Desistências (grupos): ${s.left_parties}`,
    `Taxa de atendimento: ${num(s.service_rate * 100, 1)}%`,
    "",
    `Espera média por mesa: ${num(s.avg_table_wait_minutes, 2)} min`,
    `Espera média buffet: ${num(s.avg_buffet_wait_minutes, 2)} min`,
    `Tempo médio total no sistema: ${num(s.avg_total_time_minutes, 2)} min`,
    `P90 tempo total: ${num(s.p90_total_time_minutes, 2)} min`,
    `Fila máxima mesa: ${s.max_table_queue}`,
    `Fila máxima buffet: ${s.max_buffet_queue}`,
    `Utilização global de mesas: ${num(s.table_utilization_overall * 100, 1)}%`,
    "",
    `Segmento Reserva -> atendimento ${num((r.service_rate || 0) * 100, 1)}%, espera mesa ${num(r.avg_table_wait_minutes || 0, 2)} min`,
    `Segmento Walk-in -> atendimento ${num((w.service_rate || 0) * 100, 1)}%, espera mesa ${num(w.avg_table_wait_minutes || 0, 2)} min`,
    "",
    "Utilização por capacidade:",
    utilRows || "- sem dados",
  ].join("\n");
}

function aggregateToText(aggregate) {
  const keys = [
    ["service_rate", "Taxa de atendimento"],
    ["avg_table_wait_minutes", "Espera média mesa (min)"],
    ["avg_buffet_wait_minutes", "Espera média buffet (min)"],
    ["avg_total_time_minutes", "Tempo médio total (min)"],
    ["table_utilization_overall", "Utilização global de mesas"],
    ["left_parties", "Desistências (grupos)"],
  ];
  const lines = ["Monte Carlo (média / p10 / p90):"];
  for (const [key, label] of keys) {
    const row = aggregate[key];
    if (!row) continue;
    lines.push(`${label}: ${num(row.mean, 3)} / ${num(row.p10, 3)} / ${num(row.p90, 3)}`);
  }
  return lines.join("\n");
}

function setReport(text) {
  $("report-output").textContent = text;
}

function updateFromSnapshot(snapshot) {
  state.lastSnapshot = snapshot;
  setStatus(snapshot);
  appendCharts(snapshot);
  updateParticles(snapshot);
}

function setRunning(running) {
  state.running = running;
  $("btn-start").disabled = running;
  $("btn-headless").disabled = running;
}

function stopRealtime() {
  if (state.ws) {
    state.ws.close();
    state.ws = null;
  }
  setRunning(false);
}

function startRealtime() {
  if (state.running) return;
  let config;
  try {
    config = buildConfigFromForm();
  } catch (err) {
    setReport(`Erro de configuração: ${err.message}`);
    return;
  }
  setRunning(true);
  state.particles.clear();
  resetCharts();
  setReport("Simulação em tempo real iniciada...");

  const speed = Number($("speed").value || 1);
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws/simulate`);
  state.ws = ws;

  ws.onopen = () => {
    ws.send(
      JSON.stringify({
        config,
        speed,
        base_ms_per_sim_minute: 22,
      }),
    );
  };

  ws.onmessage = (evt) => {
    const msg = JSON.parse(evt.data);
    if (msg.type === "snapshot") {
      updateFromSnapshot(msg.snapshot);
      return;
    }
    if (msg.type === "final") {
      setReport(reportToText(msg.report));
      stopRealtime();
      return;
    }
    if (msg.type === "error") {
      setReport(`Erro no streaming: ${msg.message}`);
      stopRealtime();
    }
  };

  ws.onerror = () => {
    setReport("Falha de conexão WebSocket.");
    stopRealtime();
  };

  ws.onclose = () => {
    state.ws = null;
    setRunning(false);
  };
}

async function runHeadless() {
  if (state.running) return;
  let config;
  try {
    config = buildConfigFromForm();
  } catch (err) {
    setReport(`Erro de configuração: ${err.message}`);
    return;
  }
  setRunning(true);
  resetCharts();
  state.particles.clear();
  setReport("Executando simulação sem visualização...");

  try {
    const replications = Number($("replications").value || 1);
    const res = await fetch("/api/simulate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        config,
        replications,
        include_timeseries: true,
      }),
    });
    if (!res.ok) throw new Error(`Falha HTTP ${res.status}`);
    const data = await res.json();

    if (data.mode === "single_run") {
      const ts = data.timeseries || [];
      ts.forEach((snap) => appendCharts(snap));
      if (ts.length) {
        updateParticles(ts[ts.length - 1]);
        setStatus(ts[ts.length - 1]);
      }
      setReport(reportToText(data.report));
    } else {
      const ts = data.timeseries_sample || [];
      ts.forEach((snap) => appendCharts(snap));
      if (ts.length) {
        updateParticles(ts[ts.length - 1]);
        setStatus(ts[ts.length - 1]);
      }
      setReport(`${aggregateToText(data.aggregate)}\n\nAmostra de uma execução:\n${reportToText(data.report_sample)}`);
    }
  } catch (err) {
    setReport(`Erro no modo sem visualização: ${err.message}`);
  } finally {
    setRunning(false);
  }
}

function bindUI() {
  ui.start = $("btn-start");
  ui.stop = $("btn-stop");
  ui.headless = $("btn-headless");

  ui.start.addEventListener("click", startRealtime);
  ui.stop.addEventListener("click", stopRealtime);
  ui.headless.addEventListener("click", runHeadless);
}

async function init() {
  state.queueChart = makeQueueChart();
  state.flowChart = makeFlowChart();
  bindUI();
  drawCanvas();

  try {
    const cfg = await loadDefaultConfig();
    fillForm(cfg);
    setReport("Configuração padrão carregada. Ajuste os parâmetros e execute.");
  } catch (err) {
    setReport(`Erro ao carregar configuração: ${err.message}`);
  }
}

window.addEventListener("beforeunload", () => {
  if (state.ws) state.ws.close();
  if (state.animationHandle) cancelAnimationFrame(state.animationHandle);
});

document.addEventListener("DOMContentLoaded", init);
