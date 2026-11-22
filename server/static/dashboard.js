import { CloudViewer } from "./viewer/cloud.js";
import { Playback } from "./viewer/playback.js";
import { MeshPanel } from "./viewer/mesh.js";

const byId = (id) => document.getElementById(id);
const api = "/api/sessions";
const state = {
  token: "", session: "", cloud: [], cloudCount: -1,
  cleanCloud: [], useCleanCloud: false, truncatedCloud: false,
  page: 0, nextPage: 0, pages: [], hasPoints: false, hasPose: false,
  busy: false, pending: false,
};

let cloud;
try {
  cloud = new CloudViewer(byId("cloud"), byId("measurement"));
} catch {
  byId("cloud-error").hidden = false;
  byId("cloud-error").textContent = "3D rendering needs WebGL. Timeline, recordings and downloads are available.";
  byId("cloud").hidden = true;
  byId("cloud-fit").disabled = true;
  byId("cloud-measure").disabled = true;
}

const playback = new Playback(
  request,
  (samples) => {
    state.hasPose = samples.some((sample) => sample.tracking === "TRACKING" && sample.pose);
    cloud?.setPath(samples);
    updateVisual();
  },
  (pose) => cloud?.setPose(pose),
);
const mesh = new MeshPanel(request, cloud, () => showCloud(false));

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

function postJson(path, body, signal) {
  return request(path, {
    method: "POST",
    signal,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

function setSession(id) {
  state.sessionController?.abort();
  state.cleanController?.abort();
  state.sessionController = new AbortController();
  state.session = id;
  state.cloud = [];
  state.cloudCount = -1;
  state.cleanCloud = [];
  state.useCleanCloud = false;
  state.truncatedCloud = false;
  state.hasPoints = false;
  state.hasPose = false;
  state.page = 0;
  state.nextPage = 0;
  state.pages = [];
  byId("match").textContent = "";
  byId("cleanup-status").textContent = "";
  byId("details").hidden = true;
  byId("reference").reset();
  byId("locate").reset();
  playback.reset(id);
  mesh.reset(id);
  showCloud(true);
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
  state.hasPoints = session.fused_points > 0;
  playback.updateSession(session);
  mesh.update(session);
  updateVisual();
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

function updateVisual() {
  byId("visual").hidden = !state.hasPoints && !state.hasPose;
  for (const section of document.querySelectorAll(".geometry-only")) section.hidden = !state.hasPoints;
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

function showCloud(fit = false) {
  byId("cloud-raw").setAttribute("aria-pressed", String(!state.useCleanCloud));
  byId("cleanup-preview").setAttribute("aria-pressed", String(state.useCleanCloud));
  byId("sample").textContent = state.useCleanCloud
    ? state.cleanCloud.length.toLocaleString() + " cleaned fused voxels shown."
    : state.cloud.length.toLocaleString() + " fused voxels shown"
      + (state.truncatedCloud ? " from the X–Y–Z ordered preview. PLY contains every fused voxel." : ".");
  cloud?.setPoints(state.useCleanCloud ? state.cleanCloud : state.cloud, fit);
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
    const { signal } = state.sessionController;
    const path = api + "/" + id;
    const [detail, observations] = await Promise.all([
      request(path, { signal }, token).then((response) => response.json()),
      request(path + "/radio?offset=" + offset, { signal }, token).then((response) => response.json()),
    ]);
    if (id !== state.session || token !== state.token || offset !== state.page) return;
    showSession(detail);
    showRadio(observations);
    if (detail.fused_points && detail.measured_points !== state.cloudCount) {
      const data = await (await request(path + "/points?limit=50000", { signal }, token)).json();
      if (id !== state.session || token !== state.token) return;
      const first = state.cloudCount === -1;
      state.cloud = data.points;
      state.cloudCount = data.measured_points;
      state.truncatedCloud = data.truncated;
      if (!state.useCleanCloud) showCloud(first);
    }
  } catch (error) {
    if (token === state.token && error.name !== "AbortError") {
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
  loadReferences();
});

byId("cloud-fit").addEventListener("click", () => cloud?.fit());
byId("cloud-measure").addEventListener("click", (event) => {
  mesh.hide();
  showCloud(false);
  const button = event.currentTarget;
  const enabled = button.getAttribute("aria-pressed") !== "true";
  button.setAttribute("aria-pressed", String(enabled));
  cloud?.setPicking(enabled);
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
  const { signal } = state.sessionController;
  const form = new FormData(event.target);
  try {
    const result = await (await postJson(api + "/" + id + "/radio/references", {
      sequence: Number(form.get("sequence")),
      xyz: ["x", "y", "z"].map((axis) => Number(form.get(axis))),
    }, signal)).json();
    if (!signal.aborted) {
      byId("match").textContent = "Saved known reference from packet " + result.reference_sequence + ".";
      refresh();
    }
  } catch (error) {
    if (!signal.aborted) byId("match").textContent = error.message;
  }
});

byId("locate").addEventListener("submit", async (event) => {
  event.preventDefault();
  const id = state.session;
  const { signal } = state.sessionController;
  const path = api + "/" + id + "/radio";
  const sequence = Number(new FormData(event.target).get("sequence"));
  try {
    const result = await (await postJson(path + "/query", { sequence }, signal)).json();
    const margin = result.next_match_margin_db === null
      ? "Only one eligible reference."
      : "Next match margin " + result.next_match_margin_db + " dB.";
    if (!signal.aborted) {
      byId("match").textContent = "Reference packet " + result.reference_sequence + " at ("
        + result.reference_xyz.join(", ") + ") m. " + result.overlap + " shared APs, "
        + result.rssi_rmse_db + " dB RSSI error. " + margin + " Position error unmeasured.";
    }
  } catch (error) {
    if (!signal.aborted) byId("match").textContent = error.message;
  }
});

byId("cloud-raw").addEventListener("click", () => {
  mesh.hide();
  state.cleanController?.abort();
  state.useCleanCloud = false;
  showCloud(true);
});

function cleanupQuery() {
  return new URLSearchParams(new FormData(byId("cleanup-settings")));
}

async function previewCleanup() {
  const form = byId("cleanup-settings");
  if (!form.reportValidity()) return;
  mesh.hide();
  state.cleanController?.abort();
  state.cleanController = new AbortController();
  const { signal } = state.cleanController;
  const id = state.session;
  const token = state.token;
  const query = cleanupQuery();
  query.set("include_points", "true");
  byId("cleanup-status").textContent = "Filtering recorded points…";
  try {
    const result = await (await request(api + "/" + id + "/cleanup?" + query, { signal }, token)).json();
    if (signal.aborted) return;
    state.cleanCloud = result.filtered_points;
    cloud?.hideSurface();
    state.useCleanCloud = true;
    showCloud(true);
    const { confidence, radius_metres, min_neighbors } = result.parameters;
    byId("cleanup-status").textContent = "Cleanup retained " + result.retained_points.toLocaleString()
      + " of " + result.input_points.toLocaleString() + " fused points. Removed "
      + result.removed_low_confidence.toLocaleString() + " below confidence " + confidence
      + " and " + result.removed_isolated.toLocaleString() + " with fewer than "
      + min_neighbors + " other points within " + radius_metres + " m.";
  } catch (error) {
    if (!signal.aborted) byId("cleanup-status").textContent = error.message;
  }
}

byId("cleanup-preview").addEventListener("click", previewCleanup);
byId("cleanup-settings").addEventListener("submit", (event) => {
  event.preventDefault();
  previewCleanup();
});

for (const button of document.querySelectorAll("[data-export]")) {
  button.addEventListener("click", async () => {
    const id = state.session;
    const format = button.dataset.export;
    const { signal } = state.sessionController;
    const query = format.startsWith("cleaned_") ? cleanupQuery() : new URLSearchParams();
    if (format.startsWith("cleaned_") && !byId("cleanup-settings").reportValidity()) return;
    query.set("format", format);
    button.disabled = true;
    try {
      const response = await request(api + "/" + id + "/export?" + query, { signal });
      const data = await response.blob();
      if (signal.aborted) return;
      const url = URL.createObjectURL(data);
      const link = document.createElement("a");
      const suffix = format.startsWith("cleaned_") ? "-cleaned." + format.slice(8) : "." + format;
      link.download = "walkmap-" + id + suffix;
      link.href = url;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      if (!signal.aborted) byId("status").textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
}

async function loadReferences() {
  const panel = byId("room-references");
  const token = state.token;
  panel.textContent = "";
  try {
    const { items } = await (await request("/api/references", {}, token)).json();
    if (token !== state.token) return;
    if (!items?.length) {
      panel.textContent = "No local room references are saved.";
      return;
    }
    const description = document.createElement("dl");
    for (const item of items) {
      if (!item || typeof item !== "object" || Array.isArray(item)) continue;
      const row = document.createElement("div");
      const term = document.createElement("dt");
      const value = document.createElement("dd");
      const { name, label, description: details, ...estimates } = item;
      term.textContent = name ?? label ?? "Reference";
      const dimensions = Object.entries(estimates).map(([key, estimate]) => {
        const label = key.replaceAll("_", " ");
        const text = Array.isArray(estimate) && estimate.every(Number.isFinite)
          ? estimate.join("–")
          : (typeof estimate === "object" ? JSON.stringify(estimate) : estimate);
        return label + " " + text;
      });
      value.textContent = [details, ...dimensions].filter(Boolean).join(" · ");
      row.append(term, value);
      description.append(row);
    }
    panel.replaceChildren(description);
  } catch (error) {
    if (token === state.token) panel.textContent = "Local references are unavailable. " + error.message;
  }
}

setInterval(refresh, 3500);
