const byId = (id) => document.getElementById(id);
const VIDEO_LIMIT = 64 * 1024 * 1024;
const JPEG_LIMIT = 512 * 1024;
const TIMELINE_LIMIT = 10000;
const AXIS_COLORS = ["#8d3b39", "#20745f", "#3c5caf"];

async function boundedBlob(response, maxBytes, type) {
  if (!response.headers.get("Content-Type")?.toLowerCase().startsWith(type)) {
    await response.body?.cancel();
    throw new Error("Receiver returned an unexpected media type.");
  }
  const reader = response.body.getReader();
  const parts = [];
  let size = 0;
  try {
    const length = response.headers.get("Content-Length");
    if (length && Number(length) > maxBytes) throw new Error("Media exceeds the viewer byte limit.");
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > maxBytes) throw new Error("Media exceeds the viewer byte limit.");
      parts.push(value);
    }
  } catch (error) {
    await reader.cancel().catch(() => {});
    throw error;
  } finally {
    reader.releaseLock();
  }
  return new Blob(parts, { type });
}

function sidecarIndex(frames, seconds) {
  let lower = 0, upper = frames.length;
  while (lower < upper) {
    const middle = Math.floor((lower + upper) / 2);
    if (frames[middle].time_seconds <= seconds + 0.000001) lower = middle + 1;
    else upper = middle;
  }
  return lower - 1;
}

function drawSensor(samples, sensor, selected) {
  const canvas = byId("imu-plot");
  const ctx = canvas.getContext("2d");
  const width = canvas.width, height = canvas.height;
  ctx.clearRect(0, 0, width, height);
  const populated = samples.filter((sample) => sample.sensor_stats?.[sensor]?.mean?.length);
  const legend = byId("imu-legend");
  if (!populated.length) {
    legend.textContent = "No sensor observations in the loaded packets.";
    return;
  }
  const elapsed = (sample) => (sample.timestamp_ns - samples[0].timestamp_ns) / 1e9;
  const duration = Math.max(...samples.map(elapsed), 0.01);
  const extent = Math.max(0.01, ...populated.map((sample) => Math.max(
    ...sample.sensor_stats[sensor].mean.slice(0, 3).map(Math.abs),
  )));
  const x = (sample) => 48 + (width - 68) * elapsed(sample) / duration;
  const y = (value) => height / 2 - value * (height - 44) / (2 * extent);
  ctx.font = "12px system-ui";
  ctx.fillStyle = "#344c53";
  ctx.fillText("+ " + extent.toPrecision(3), 4, 20);
  ctx.fillText("− " + extent.toPrecision(3), 4, height - 16);
  ctx.fillText("0 s", 48, height - 5);
  ctx.fillText(duration.toFixed(1) + " s", width - 64, height - 5);
  ctx.strokeStyle = "#b8c6c6";
  ctx.beginPath();
  ctx.moveTo(48, y(0));
  ctx.lineTo(width - 20, y(0));
  ctx.stroke();
  if (selected) {
    ctx.strokeStyle = "#865c35";
    ctx.beginPath();
    ctx.moveTo(x(selected), 10);
    ctx.lineTo(x(selected), height - 18);
    ctx.stroke();
  }
  AXIS_COLORS.forEach((color, axis) => {
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = 2;
    ctx.beginPath();
    let previous = null;
    for (const sample of populated) {
      const value = sample.sensor_stats[sensor].mean[axis];
      if (!Number.isFinite(value)) continue;
      if (previous && elapsed(sample) - elapsed(previous) < 5) ctx.lineTo(x(sample), y(value));
      else ctx.moveTo(x(sample), y(value));
      previous = sample;
    }
    ctx.stroke();
    for (const sample of populated) {
      const value = sample.sensor_stats[sensor].mean[axis];
      if (Number.isFinite(value)) ctx.fillRect(x(sample) - 1, y(value) - 1, 2, 2);
    }
  });
  legend.textContent = "X burgundy · Y green · Z blue · elapsed packet time (s). Values retain source sensor units.";
}

export class Playback {
  constructor(request, setPath, setPose) {
    this.request = request;
    this.setPath = setPath;
    this.setPose = setPose;
    this.video = byId("capture-video");
    this.frame = byId("camera-frame");
    this.slider = byId("timeline-scrub");
    this.sensor = byId("imu-sensor");
    this.reset("");
    byId("timeline-more").addEventListener("click", () => this.loadPage());
    byId("timeline-prev").addEventListener("click", () => this.selectIndex(Number(this.slider.value) - 1));
    byId("timeline-next").addEventListener("click", () => this.selectIndex(Number(this.slider.value) + 1));
    this.slider.addEventListener("input", () => this.selectIndex(Number(this.slider.value)));
    this.sensor.addEventListener("change", () => this.plot());
    byId("video-build").addEventListener("click", () => this.videoAction());
    this.video.addEventListener("play", () => {
      this.followVideo = true;
      this.packetRequest?.abort();
      this.readSequence = null;
      this.releaseFrame();
      byId("frame-status").textContent = "Pause playback to inspect the selected JPEG.";
      byId("packet-detail").textContent = "";
      byId("packet-status").textContent = "Pause playback to inspect the selected packet.";
      this.watchVideoFrames();
    });
    this.video.addEventListener("seeking", () => { this.followVideo = true; });
    for (const event of ["pause", "seeked", "ended"]) {
      this.video.addEventListener(event, () => {
        if (this.followVideo) this.syncVideo(this.video.currentTime, this.video.paused);
      });
    }
    this.video.addEventListener("timeupdate", () => {
      if (this.followVideo && !this.video.requestVideoFrameCallback) this.syncVideo(this.video.currentTime, false);
    });
    this.video.addEventListener("error", () => {
      if (this.videoUrl) this.videoFailure("The browser could not decode the local MP4.");
    });
  }

  reset(id) {
    this.controller?.abort();
    this.packetRequest?.abort();
    this.videoCheck?.abort();
    clearTimeout(this.timer);
    this.session = id;
    this.controller = new AbortController();
    this.base = "/api/sessions/" + id;
    this.samples = [];
    this.indices = new Map();
    this.offset = 0;
    this.hasMore = false;
    this.selected = null;
    this.readSequence = null;
    this.paging = false;
    this.videoBusy = false;
    this.videoStatus = null;
    this.finished = false;
    this.recordedFrames = 0;
    this.followVideo = false;
    this.sidecar = [];
    this.sidecarBySequence = new Map();
    this.releaseVideo();
    this.releaseFrame();
    this.setPath([]);
    this.setPose(null);
    this.sensor.replaceChildren();
    this.sensor.disabled = true;
    byId("timeline-status").textContent = "";
    byId("timeline-selected").textContent = "";
    byId("video-status").textContent = "";
    byId("video-build").hidden = true;
    byId("video-build").disabled = false;
    byId("frame-status").textContent = "";
    byId("packet-status").textContent = "";
    byId("packet-detail").textContent = "";
    this.plot();
    this.controls();
    if (id) {
      this.loadPage();
      this.checkVideo();
    }
  }

  releaseVideo() {
    if (this.videoCallback != null) this.video.cancelVideoFrameCallback?.(this.videoCallback);
    this.videoCallback = null;
    const url = this.videoUrl;
    this.videoUrl = null;
    this.video.hidden = true;
    this.video.pause();
    this.video.removeAttribute("src");
    this.video.load();
    if (url) URL.revokeObjectURL(url);
  }

  releaseFrame() {
    const url = this.frameUrl;
    this.frameUrl = null;
    byId("frame-view").hidden = true;
    this.frame.removeAttribute("src");
    this.frame.className = "";
    if (url) URL.revokeObjectURL(url);
  }

  controls() {
    const index = this.indices.get(this.selected);
    this.slider.disabled = !this.samples.length;
    this.slider.max = String(Math.max(0, this.samples.length - 1));
    this.slider.value = String(index ?? 0);
    this.slider.setAttribute("aria-valuetext", index !== undefined ? "Packet " + this.selected : "Select packet");
    byId("timeline-prev").disabled = index === undefined || index === 0;
    byId("timeline-next").disabled = index === undefined || index >= this.samples.length - 1;
    byId("timeline-more").disabled = this.paging || !this.hasMore || this.samples.length >= TIMELINE_LIMIT;
  }

  async loadPage() {
    if (this.paging || this.samples.length >= TIMELINE_LIMIT) return;
    const { signal } = this.controller;
    const limit = Math.min(500, TIMELINE_LIMIT - this.samples.length);
    this.paging = true;
    this.controls();
    const status = byId("timeline-status");
    status.textContent = "Loading packets…";
    try {
      const data = await (await this.request(this.base + "/timeline?offset=" + this.offset + "&limit=" + limit, { signal })).json();
      if (signal.aborted) return;
      for (const item of data.samples) {
        if (this.indices.has(item.sequence)) continue;
        this.indices.set(item.sequence, this.samples.length);
        this.samples.push(item);
      }
      this.offset = data.next_sequence;
      this.hasMore = data.has_more;
      status.textContent = this.samples.length
        ? this.samples.length.toLocaleString() + " packets loaded."
          + (this.hasMore && this.samples.length >= TIMELINE_LIMIT ? " Timeline preview is limited to 10,000 packets." : "")
        : "No capture packets yet.";
      this.setPath(this.samples);
      this.setSensors();
      if (this.selected === null && this.samples.length) this.select(this.samples[0].sequence, true);
      this.plot();
    } catch (error) {
      if (signal.aborted) return;
      status.textContent = "Timeline unavailable. " + error.message;
      this.hasMore = true;
    } finally {
      if (!signal.aborted) {
        this.paging = false;
        this.controls();
      }
    }
  }

  updateSession(session) {
    if (session.id !== this.session) return;
    if (session.next_sequence > this.offset && !this.hasMore && !this.paging) this.loadPage();
    const firstFrame = this.recordedFrames === 0 && (session.recorded_frames ?? 0) > 0;
    const justFinished = !this.finished && session.finished;
    this.recordedFrames = session.recorded_frames ?? 0;
    this.finished = session.finished;
    if (firstFrame || justFinished) this.checkVideo();
  }

  setSensors() {
    const value = this.sensor.value;
    const names = Array.from(new Set(this.samples.flatMap((sample) => Object.keys(sample.sensor_stats ?? {})))).sort();
    this.sensor.replaceChildren(...names.map((name) => new Option(name, name)));
    if (names.includes(value)) this.sensor.value = value;
    this.sensor.disabled = !names.length;
  }

  plot() {
    drawSensor(this.samples, this.sensor.value, this.samples[this.indices.get(this.selected)]);
  }

  selectIndex(index) {
    const sample = this.samples[index];
    if (!sample) return;
    const encoded = this.sidecarBySequence.get(sample.sequence);
    this.followVideo = Boolean(encoded);
    if (this.videoUrl) this.video.pause();
    this.select(sample.sequence, true);
    if (encoded && this.videoUrl) {
      this.video.currentTime = Math.min(this.video.duration || Infinity, encoded.time_seconds + 0.001);
    }
  }

  select(sequence, inspect) {
    const changed = sequence !== this.selected;
    this.selected = sequence;
    if (changed) {
      this.packetRequest?.abort();
      this.readSequence = null;
      const sample = this.samples[this.indices.get(sequence)];
      const packetTime = sample ? ((sample.timestamp_ns - this.samples[0].timestamp_ns) / 1e9).toFixed(3) + " s elapsed" : "";
      byId("timeline-selected").textContent = sample
        ? ["Packet " + sequence, packetTime, sample.tracking, sample.source, sample.point_count + " input points"].join(" · ")
        : "Packet " + sequence + " · outside loaded timeline";
      this.setPose(sample?.tracking === "TRACKING" ? sample.pose : null);
      this.controls();
      this.plot();
    }
    if (inspect && this.readSequence !== sequence) this.inspect(sequence);
  }

  async inspect(sequence) {
    this.packetRequest?.abort();
    this.packetRequest = new AbortController();
    const { signal } = this.packetRequest;
    const sample = this.samples[this.indices.get(sequence)];
    const base = this.base;
    this.readSequence = sequence;
    this.releaseFrame();
    const packetStatus = byId("packet-status");
    const frameStatus = byId("frame-status");
    byId("packet-detail").textContent = "";
    packetStatus.textContent = "Loading packet…";
    frameStatus.textContent = "Checking recorded frame…";
    try {
      const packet = await (await this.request(base + "/packets/" + sequence, { signal })).json();
      if (signal.aborted) return;
      const { points, camera_frame: frame, ...values } = packet;
      byId("packet-detail").textContent = JSON.stringify({
        ...values, point_count: points?.length ?? 0, camera_frame: frame ?? null,
      }, null, 2);
      packetStatus.textContent = "Packet " + sequence + " contains "
        + (packet.sensors?.length ?? 0) + " raw sensor samples and "
        + (packet.wifi?.length ?? 0) + " Wi-Fi observations.";
      if (!sample) {
        byId("timeline-selected").textContent = "Packet " + sequence + " · " + packet.tracking + " · " + packet.source;
        this.setPose(packet.tracking === "TRACKING" ? packet.pose : null);
      }
      if (!frame) {
        frameStatus.textContent = "This packet has no recorded camera frame.";
        return;
      }
      const image = await boundedBlob(await this.request(base + "/frames/" + sequence, { signal }), JPEG_LIMIT, "image/jpeg");
      if (signal.aborted) return;
      this.frameUrl = URL.createObjectURL(image);
      this.frame.className = "rotation-" + frame.rotation_degrees;
      this.frame.src = this.frameUrl;
      this.frame.alt = "Recorded camera frame from packet " + sequence;
      byId("frame-view").hidden = false;
      frameStatus.textContent = "Packet " + sequence + " · " + frame.width + " × " + frame.height + " recorded pixels";
    } catch (error) {
      if (!signal.aborted) {
        frameStatus.textContent = error.message;
        if (!byId("packet-detail").textContent) packetStatus.textContent = "Packet unavailable. " + error.message;
      }
    }
  }

  async checkVideo(message = "") {
    clearTimeout(this.timer);
    if (!this.session) return;
    this.videoCheck?.abort();
    this.videoCheck = new AbortController();
    const { signal } = this.videoCheck;
    try {
      const status = await (await this.request(this.base + "/video", { signal })).json();
      if (!signal.aborted) this.showVideoStatus(status, message);
    } catch (error) {
      if (!signal.aborted) {
        this.videoStatus = null;
        this.videoFailure(message ? message + " " + error.message : error.message);
      }
    }
  }

  showVideoStatus(status, message = "") {
    this.videoStatus = status;
    const button = byId("video-build");
    const description = byId("video-status");
    const reason = typeof status.reason === "string" ? " " + status.reason : "";
    button.hidden = !["not_built", "ready", "error"].includes(status.status) || Boolean(this.videoUrl);
    button.disabled = this.videoBusy || (status.status === "not_built" && !this.finished && !status.finished);
    button.textContent = status.status === "ready" ? "Load recorded video" : "Build local MP4";
    const labels = {
      unavailable: "No camera video is available for this capture.",
      not_built: this.finished || status.finished ? "Build an MP4 from the saved camera frames." : "MP4 builds are available after capture finishes.",
      building: "Building a local MP4 from recorded frames…",
      ready: "MP4 ready · " + (status.frame_count ?? "recorded") + " frames.",
      error: "The local video build failed.",
    };
    description.textContent = (labels[status.status] ?? "Video status unavailable.") + reason
      + (message ? " " + message : "");
    if (status.status === "building") this.timer = setTimeout(() => this.checkVideo(), 1500);
    if (this.videoUrl) this.describeVideo();
  }

  videoFailure(message) {
    this.releaseVideo();
    byId("video-status").textContent = message;
    byId("video-build").hidden = false;
    byId("video-build").textContent = this.videoStatus?.status === "ready" ? "Retry loading video" : "Retry video status";
  }

  async videoAction() {
    if (this.videoBusy) return;
    const { signal } = this.controller;
    const base = this.base;
    const loading = this.videoStatus?.status === "ready";
    this.videoCheck?.abort();
    clearTimeout(this.timer);
    this.videoBusy = true;
    byId("video-build").disabled = true;
    try {
      if (loading) {
        byId("video-status").textContent = "Loading local video…";
        const [timeline, movie] = await Promise.all([
          this.request(base + "/video/timeline", { signal }).then((response) => response.json()),
          this.request(base + "/video/file", { signal }).then((response) => boundedBlob(response, VIDEO_LIMIT, "video/mp4")),
        ]);
        if (signal.aborted) return;
        if (!timeline.frames.length) throw new Error("No recorded packet mapping is available for this MP4.");
        this.sidecar = timeline.frames;
        this.sidecarBySequence = new Map();
        for (const frame of this.sidecar) {
          if (!this.sidecarBySequence.has(frame.sequence)) this.sidecarBySequence.set(frame.sequence, frame);
        }
        this.followVideo = true;
        this.videoUrl = URL.createObjectURL(movie);
        this.video.src = this.videoUrl;
        this.video.hidden = false;
        byId("video-build").hidden = true;
        this.describeVideo();
        this.syncVideo(0, true);
      } else if (this.videoStatus) {
        const status = await (await this.request(base + "/video", { method: "POST", signal })).json();
        if (!signal.aborted) this.showVideoStatus(status);
      } else {
        await this.checkVideo();
      }
    } catch (error) {
      if (!signal.aborted) {
        if (loading) await this.checkVideo(error.message);
        else this.videoFailure(error.message);
      }
    } finally {
      if (!signal.aborted) {
        this.videoBusy = false;
        byId("video-build").disabled = this.videoStatus?.status === "not_built" && !this.finished && !this.videoStatus.finished;
      }
    }
  }

  describeVideo() {
    const gaps = this.sidecar.reduce((count, frame, index) => count + Number(
      index > 0 && frame.capture_timestamp_ns - this.sidecar[index - 1].capture_timestamp_ns > 1e9,
    ), 0);
    byId("video-status").textContent = this.sidecarBySequence.size.toLocaleString() + " recorded frames. "
      + gaps + " acquisition gaps longer than 1 s. Playback uses the recorded frame-to-packet mapping.";
  }

  watchVideoFrames() {
    if (!this.video.requestVideoFrameCallback || this.videoCallback != null) return;
    this.videoCallback = this.video.requestVideoFrameCallback((_time, frame) => {
      this.videoCallback = null;
      if (this.followVideo) this.syncVideo(frame.mediaTime, false);
      if (!this.video.paused) this.watchVideoFrames();
    });
  }

  syncVideo(seconds, inspect) {
    if (!this.videoUrl) return;
    const index = sidecarIndex(this.sidecar, seconds);
    if (index >= 0) this.select(this.sidecar[index].sequence, inspect);
  }
}
