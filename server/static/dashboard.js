"use strict";

const byId = (id) => document.getElementById(id);
const api = "/api/sessions";
const state = {
  token: "", session: "", cloud: [], cloudCount: -1,
  cleanCloud: [], useCleanCloud: false, truncatedCloud: false, cleanRequest: 0,
  angle: Math.PI / 5, page: 0, nextPage: 0, pages: [],
  busy: false, pending: false,
};

async function request(path, options = {}, token = state.token) {
  const headers = new Headers(options.headers);
  headers.set("Authorization", "Bearer " + token);
  const response = await fetch(path, { ...options, headers, cache: "no-store" });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const detail = data.detail;
    throw new Error(typeof detail === "string" ? detail : detail?.msg || "HTTP " + response.status);
  }
  return response;
}

function postJson(path, body) {
  return request(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

function setSession(id) {
  state.session = id;
  state.cloud = [];
  state.cloudCount = -1;
  state.cleanCloud = [];
  state.useCleanCloud = false;
  state.truncatedCloud = false;
  state.cleanRequest += 1;
  state.page = 0;
  state.nextPage = 0;
  state.pages = [];
  byId("match").textContent = "";
  byId("cleanup-status").textContent = "";
  byId("details").hidden = true;
  byId("reference").reset();
  byId("locate").reset();
  showCloud();
}

function nameOf(session) {
  const model = session.device.model;
  return typeof model === "string" ? model : "Capture";
}

function showSessions(sessions) {
  const list = byId("sessions");
  const wanted = JSON.stringify(sessions.map((session) => [
    session.id, nameOf(session), session.finished, session.id === state.session,
  ]));
  if (list.dataset.snapshot === wanted) return;
  list.dataset.snapshot = wanted;
  if (!sessions.length) {
    const row = document.createElement("li");
    row.textContent = "No captures yet";
    list.replaceChildren(row);
    return;
  }
  list.replaceChildren(...sessions.map((session) => {
    const row = document.createElement("li");
    const button = document.createElement("button");
    button.textContent = nameOf(session) + " · " + (session.finished ? "Finished" : "Live") + " · " + session.id.slice(0, 8);
    button.setAttribute("aria-current", String(session.id === state.session));
    button.addEventListener("click", () => {
      if (state.session === session.id) return;
      setSession(session.id);
      refresh();
    });
    row.append(button);
    return row;
  }));
}

function showSession(session) {
  byId("details").hidden = false;
  byId("session-title").textContent = nameOf(session) + " · " + new Date(session.created_at).toLocaleString();
  byId("device").textContent = JSON.stringify(session.device, null, 2);
  byId("geometry").textContent = session.fused_points
    ? "Geometry comes from measured world points supplied by the optional visual fallback."
    : "No geometric observations. This capture has no tracked visual world points to map or export.";
  byId("visual").hidden = !session.fused_points;
  const stats = {
    Packets: session.packets,
    "Sensor samples": session.sensor_samples,
    "Wi-Fi observations": session.wifi_observations,
    "Known references": session.radio_references,
    "Visual world points": session.measured_points,
    "Fused voxels": session.fused_points,
  };
  byId("metrics").replaceChildren(...Object.entries(stats).map(([key, value]) => {
    const metric = document.createElement("div");
    const label = document.createElement("dt");
    const count = document.createElement("dd");
    label.textContent = key;
    count.textContent = value.toLocaleString();
    metric.append(label, count);
    return metric;
  }));
}

function showRadio(data) {
  const rows = [];
  for (const packet of data.observations) {
    for (const item of packet.wifi) {
      const row = document.createElement("tr");
      for (const value of [packet.sequence, item.bssid_hash, item.rssi, item.frequency]) {
        const cell = document.createElement("td");
        cell.textContent = value;
        row.append(cell);
      }
      rows.push(row);
    }
  }
  byId("radios").replaceChildren(...rows);
  state.nextPage = data.next_sequence;
  byId("radio-prev").disabled = !state.pages.length;
  byId("radio-next").disabled = !data.has_more;
  const first = data.observations[0]?.sequence;
  byId("radio-status").textContent = rows.length
    ? rows.length.toLocaleString() + " Wi-Fi observations in packets " + first + "–" + (state.nextPage - 1)
    : "No Wi-Fi observations on this page.";
}

function draw() {
  const canvas = byId("cloud");
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const points = state.useCleanCloud ? state.cleanCloud : state.cloud;
  if (!points.length) return;
  const cosine = Math.cos(state.angle);
  const sine = Math.sin(state.angle);
  let left = Infinity, right = -Infinity, bottom = Infinity, top = -Infinity;
  const projected = points.map(([x, y, z, confidence]) => {
    const horizontal = x * cosine - z * sine;
    const vertical = y * 0.86 + (x * sine + z * cosine) * 0.51;
    left = Math.min(left, horizontal);
    right = Math.max(right, horizontal);
    bottom = Math.min(bottom, vertical);
    top = Math.max(top, vertical);
    return [horizontal, vertical, confidence];
  });
  const scale = Math.min((canvas.width - 50) / Math.max(right - left, .05),
    (canvas.height - 50) / Math.max(top - bottom, .05));
  for (const [x, y, confidence] of projected) {
    ctx.fillStyle = "rgba(109, 231, 197, " + (0.35 + confidence * 0.65) + ")";
    ctx.fillRect(canvas.width / 2 + (x - (right + left) / 2) * scale,
      canvas.height / 2 - (y - (bottom + top) / 2) * scale, 2, 2);
  }
}

function showCloud() {
  byId("cloud-raw").setAttribute("aria-pressed", String(!state.useCleanCloud));
  byId("cleanup-preview").setAttribute("aria-pressed", String(state.useCleanCloud));
  byId("sample").textContent = state.useCleanCloud
    ? state.cleanCloud.length.toLocaleString() + " cleaned fused voxels shown."
    : state.cloud.length.toLocaleString() + " fused voxels shown"
      + (state.truncatedCloud ? " from the X–Y–Z ordered preview. PLY contains every fused voxel." : ".");
  draw();
}

async function refresh() {
  if (!state.token) return;
  if (state.busy) {
    state.pending = true;
    return;
  }
  state.busy = true;
  const token = state.token;
  try {
    const { sessions } = await (await request(api, {}, token)).json();
    if (token !== state.token) return;
    if (!state.session && sessions.length) setSession(sessions[0].id);
    showSessions(sessions);
    byId("status").textContent = "Connected to local receiver.";
    if (!state.session) return;
    const id = state.session;
    const offset = state.page;
    const path = api + "/" + id;
    const [detail, observations] = await Promise.all([
      request(path, {}, token).then((response) => response.json()),
      request(path + "/radio?offset=" + offset, {}, token).then((response) => response.json()),
    ]);
    if (id !== state.session || token !== state.token || offset !== state.page) return;
    showSession(detail);
    showRadio(observations);
    if (detail.fused_points && detail.measured_points !== state.cloudCount) {
      const data = await (await request(path + "/points", {}, token)).json();
      if (id !== state.session || token !== state.token) return;
      state.cloud = data.points;
      state.cloudCount = data.measured_points;
      state.truncatedCloud = data.truncated;
      showCloud();
    }
  } catch (error) {
    if (token === state.token) {
      byId("status").textContent = error.message;
      byId("details").hidden = true;
    }
  } finally {
    state.busy = false;
    if (state.pending) {
      state.pending = false;
      refresh();
    }
  }
}

byId("connect").addEventListener("submit", (event) => {
  event.preventDefault();
  state.token = byId("token").value.trim();
  byId("token").value = "";
  setSession("");
  byId("sessions").replaceChildren();
  delete byId("sessions").dataset.snapshot;
  refresh();
});

byId("rotate").addEventListener("click", () => {
  state.angle += Math.PI / 8;
  draw();
});

byId("radio-prev").addEventListener("click", () => {
  if (!state.pages.length) return;
  state.page = state.pages.pop();
  refresh();
});

byId("radio-next").addEventListener("click", () => {
  if (state.nextPage <= state.page) return;
  state.pages.push(state.page);
  state.page = state.nextPage;
  refresh();
});

byId("reference").addEventListener("submit", async (event) => {
  event.preventDefault();
  const id = state.session;
  const form = new FormData(event.target);
  try {
    const result = await (await postJson(api + "/" + id + "/radio/references", {
      sequence: Number(form.get("sequence")),
      xyz: ["x", "y", "z"].map((axis) => Number(form.get(axis))),
    })).json();
    if (state.session === id) {
      byId("match").textContent = "Saved known reference from packet " + result.reference_sequence + ".";
      refresh();
    }
  } catch (error) {
    if (state.session === id) byId("match").textContent = error.message;
  }
});

byId("locate").addEventListener("submit", async (event) => {
  event.preventDefault();
  const id = state.session;
  const token = state.token;
  const path = api + "/" + id + "/radio";
  const sequence = Number(new FormData(event.target).get("sequence"));
  try {
    const result = await (await postJson(path + "/query", { sequence })).json();
    const margin = result.next_match_margin_db === null
      ? "Only one eligible reference."
      : "Next match margin " + result.next_match_margin_db + " dB.";
    if (state.session === id && state.token === token) {
      byId("match").textContent = "Reference packet " + result.reference_sequence + " at ("
        + result.reference_xyz.join(", ") + ") m. " + result.overlap + " shared APs, "
        + result.rssi_rmse_db + " dB RSSI error. " + margin + " Position error unmeasured.";
    }
  } catch (error) {
    if (state.session === id && state.token === token) byId("match").textContent = error.message;
  }
});

byId("cloud-raw").addEventListener("click", () => {
  state.cleanRequest += 1;
  state.useCleanCloud = false;
  showCloud();
});

byId("cleanup-preview").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  const id = state.session;
  const token = state.token;
  const generation = ++state.cleanRequest;
  button.disabled = true;
  try {
    const result = await (await request(api + "/" + id + "/cleanup?include_points=true", {}, token)).json();
    if (state.session !== id || state.token !== token || generation !== state.cleanRequest) return;
    state.cleanCloud = result.filtered_points;
    state.useCleanCloud = true;
    showCloud();
    const { confidence, radius_metres, min_neighbors } = result.parameters;
    byId("cleanup-status").textContent = "Cleanup retained " + result.retained_points.toLocaleString()
      + " of " + result.input_points.toLocaleString() + " fused points. Removed "
      + result.removed_low_confidence.toLocaleString() + " below confidence " + confidence
      + " and " + result.removed_isolated.toLocaleString() + " with fewer than "
      + min_neighbors + " other points within " + radius_metres + " m.";
  } catch (error) {
    if (state.session === id && state.token === token && generation === state.cleanRequest) {
      byId("cleanup-status").textContent = error.message;
    }
  } finally {
    button.disabled = false;
  }
});

for (const button of document.querySelectorAll("[data-export]")) {
  button.addEventListener("click", async () => {
    const id = state.session;
    const format = button.dataset.export;
    button.disabled = true;
    try {
      const response = await request(api + "/" + id + "/export?format=" + format);
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      const suffix = format.startsWith("cleaned_") ? "-cleaned." + format.slice(8) : "." + format;
      link.download = "walkmap-" + id + suffix;
      link.href = url;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      byId("status").textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
}

setInterval(refresh, 3500);
