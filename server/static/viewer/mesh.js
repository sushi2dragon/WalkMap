const byId = (id) => document.getElementById(id);

async function bounded(response, maximum, type) {
  if (!response.headers.get("content-type")?.startsWith(type)) throw new Error("Unexpected mesh asset type");
  const reader = response.body.getReader();
  let size = 0;
  const chunks = [];
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > maximum) throw new Error("Mesh asset exceeds viewer budget");
      chunks.push(value);
    }
  } catch (error) {
    await reader.cancel().catch(() => {});
    throw error;
  } finally {
    reader.releaseLock();
  }
  return new Blob(chunks, { type });
}

export class MeshPanel {
  constructor(request, cloud, showPoints) {
    this.request = request;
    this.cloud = cloud;
    byId("mesh-kind").addEventListener("change", () => {
      this.reset(this.id);
      showPoints();
    });
    byId("mesh-build").addEventListener("click", () => this.action());
    byId("mesh-download").addEventListener("click", () => this.download());
    this.reset("");
  }

  reset(id) {
    this.viewEpoch = (this.viewEpoch ?? 0) + 1;
    this.controller?.abort();
    this.controller = new AbortController();
    this.cloud?.clearSurface();
    this.id = id;
    this.state = null;
    this.busy = false;
    this.finished = false;
    this.kind = byId("mesh-kind").value;
    this.base = "/api/sessions/" + id + "/mesh/" + this.kind;
    byId("mesh-report").textContent = "";
    byId("mesh-status").textContent = id ? "Checking textured mesh…" : "Select a capture.";
    byId("mesh-build").disabled = true;
    byId("mesh-download").disabled = true;
    if (id) this.check();
  }

  hide() {
    this.viewEpoch += 1;
    this.cloud?.hideSurface();
  }

  update(session) {
    if (session.id !== this.id) return;
    const changed = session.finished && !this.finished;
    this.finished = session.finished;
    if (changed && !this.busy) this.check();
  }

  async check() {
    const { signal } = this.controller;
    try {
      const state = await (await this.request(this.base, { signal })).json();
      if (!signal.aborted) this.show(state);
    } catch (error) {
      if (!signal.aborted) byId("mesh-status").textContent = error.message;
    }
  }

  show(state) {
    this.state = state;
    const ready = state.status === "ready";
    byId("mesh-build").textContent = ready ? "Show textured mesh" : "Build depth patches";
    byId("mesh-build").disabled = this.busy || !this.cloud || (!ready && !(state.can_build && this.finished));
    byId("mesh-download").disabled = !ready || this.busy;
    const label = this.kind === "video" ? "Video-derived experimental mesh" : "Measured-depth textured patches";
    byId("mesh-status").textContent = label + ": " + (
      ready ? "ready. Missing surfaces remain open; triangles interpolate between supported points."
      : state.status === "no_supported_surface" ? "no triangles passed the geometry checks."
      : state.reason ?? state.status);
    byId("mesh-report").textContent = state.report ? JSON.stringify(state.report, null, 2) : "";
  }

  async load(signal, base, epoch) {
    const data = JSON.parse(await (await bounded(await this.request(base + "/assets/mesh.json", { signal }),
      16 * 1024 * 1024, "application/json")).text());
    if (!Array.isArray(data.patches) || data.patches.length > 32) throw new Error("Invalid mesh patch count");
    const images = [];
    let vertices = 0;
    for (const patch of data.patches) {
      vertices += patch.vertices?.length / 3;
      if (!/^texture-[0-9]+\.jpg$/.test(patch.texture) || !Array.isArray(patch.vertices)
          || patch.vertices.length % 3 || vertices > 100000 || patch.uvs?.length !== patch.vertices.length / 3 * 2
          || !Array.isArray(patch.triangles) || patch.triangles.length % 3 || patch.triangles.length > 600000
          || !patch.vertices.every(Number.isFinite) || !patch.uvs.every(Number.isFinite)
          || !patch.triangles.every((n) => Number.isInteger(n) && n >= 0 && n < patch.vertices.length / 3)) {
        throw new Error("Invalid or oversized mesh geometry");
      }
      const blob = await bounded(await this.request(base + "/assets/" + patch.texture, { signal }),
        512 * 1024, "image/jpeg");
      const url = URL.createObjectURL(blob);
      try {
        const image = new Image();
        image.src = url;
        await image.decode();
        if (image.width > 1280 || image.height > 1280) throw new Error("Texture dimensions exceed budget");
        images.push(image);
      } finally {
        URL.revokeObjectURL(url);
      }
      if (signal.aborted || epoch !== this.viewEpoch) return;
    }
    if (!signal.aborted && epoch === this.viewEpoch) {
      this.cloud.showSurface(data.patches, images);
      byId("cloud-measure").setAttribute("aria-pressed", "false");
      byId("cloud-raw").setAttribute("aria-pressed", "false");
      byId("cleanup-preview").setAttribute("aria-pressed", "false");
      byId("sample").textContent = "Textured surface patches; switch to a point cloud to inspect measured samples.";
    }
  }

  async action() {
    if (this.busy) return;
    const { signal } = this.controller;
    const base = this.base;
    const epoch = ++this.viewEpoch;
    this.busy = true;
    byId("mesh-build").disabled = true;
    byId("mesh-status").textContent = "Preparing textured surface…";
    try {
      if (this.state?.status !== "ready") {
        const state = await (await this.request(base, { method: "POST", signal })).json();
        if (signal.aborted) return;
        this.show(state);
      }
      if (this.state?.status === "ready" && epoch === this.viewEpoch) await this.load(signal, base, epoch);
      if (!signal.aborted && this.state) this.show(this.state);
    } catch (error) {
      if (!signal.aborted) {
        await this.check();
        if (!signal.aborted) byId("mesh-status").textContent += " " + error.message;
      }
    } finally {
      if (!signal.aborted) {
        this.busy = false;
        byId("mesh-build").disabled = !this.cloud || !(this.state?.status === "ready" || (this.state?.can_build && this.finished));
        byId("mesh-download").disabled = this.state?.status !== "ready";
      }
    }
  }

  async download() {
    const { signal } = this.controller;
    const kind = this.kind, id = this.id;
    try {
      const blob = await bounded(await this.request(this.base + "/assets/model.zip", { signal }),
        64 * 1024 * 1024, "application/zip");
      if (signal.aborted) return;
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "walkmap-" + id + "-" + kind + "-textured.zip";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (error) {
      if (!signal.aborted) byId("mesh-status").textContent = error.message;
    }
  }
}
