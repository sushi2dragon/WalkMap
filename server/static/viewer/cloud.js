import * as THREE from "./vendor/three.module.js";
import { OrbitControls } from "./vendor/OrbitControls.js";

const DEFAULT_VIEW = new THREE.Vector3(1.15, 0.85, 1.45).normalize();

export class CloudViewer {
  constructor(canvas, status) {
    this.canvas = canvas;
    this.status = status;
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x0b1c24);
    this.camera = new THREE.PerspectiveCamera(50, 1, 0.001, 1e6);
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    this.controls = new OrbitControls(this.camera, canvas);
    this.controls.addEventListener("change", () => this.render());
    this.points = new THREE.Points(new THREE.BufferGeometry(), new THREE.PointsMaterial({
      vertexColors: true, size: 3, sizeAttenuation: false,
    }));
    this.path = new THREE.LineSegments(new THREE.BufferGeometry(), new THREE.LineBasicMaterial({ color: 0xf4aa54 }));
    this.markers = new THREE.Points(new THREE.BufferGeometry(), new THREE.PointsMaterial({
      color: 0xffd392, size: 10, sizeAttenuation: false, depthTest: false,
    }));
    this.measureLine = new THREE.Line(new THREE.BufferGeometry(), new THREE.LineBasicMaterial({
      color: 0xffd392, depthTest: false,
    }));
    this.axes = new THREE.AxesHelper(0.5);
    this.pose = new THREE.LineSegments(
      new THREE.BufferGeometry().setAttribute("position", new THREE.Float32BufferAttribute([
        0, 0, 0, -0.10, 0.07, -0.20, 0, 0, 0, 0.10, 0.07, -0.20,
        0, 0, 0, 0.10, -0.07, -0.20, 0, 0, 0, -0.10, -0.07, -0.20,
        -0.10, 0.07, -0.20, 0.10, 0.07, -0.20, 0.10, 0.07, -0.20, 0.10, -0.07, -0.20,
        0.10, -0.07, -0.20, -0.10, -0.07, -0.20, -0.10, -0.07, -0.20, -0.10, 0.07, -0.20,
      ], 3)),
      new THREE.LineBasicMaterial({ color: 0xffdfb2, depthTest: false }),
    );
    this.pose.visible = false;
    this.scene.add(this.points, this.path, this.axes, this.pose, this.markers, this.measureLine);
    this.surface = new THREE.Group();
    this.surface.visible = false;
    this.scene.add(this.surface);
    this.picks = [];
    this.picking = false;
    this.fit();
    new ResizeObserver(() => this.resize()).observe(canvas);
    canvas.addEventListener("pointerdown", (event) => {
      this.pointerOrigin = [event.clientX, event.clientY];
    });
    canvas.addEventListener("click", (event) => {
      if (this.picking && this.pointerOrigin
          && Math.hypot(event.clientX - this.pointerOrigin[0], event.clientY - this.pointerOrigin[1]) < 5) {
        this.pick(event);
      }
    });
  }

  render() {
    this.renderer.render(this.scene, this.camera);
  }

  clearSurface() {
    for (const mesh of [...this.surface.children]) {
      mesh.geometry.dispose();
      mesh.material.map?.dispose();
      mesh.material.dispose();
      this.surface.remove(mesh);
    }
    this.hideSurface();
  }

  hideSurface() {
    this.surface.visible = false;
    this.points.visible = true;
    this.render();
  }

  showSurface(patches, images) {
    this.clearSurface();
    patches.forEach((patch, index) => {
      const texture = new THREE.Texture(images[index]);
      texture.colorSpace = THREE.SRGBColorSpace;
      texture.needsUpdate = true;
      const geometry = new THREE.BufferGeometry()
        .setAttribute("position", new THREE.Float32BufferAttribute(patch.vertices, 3))
        .setAttribute("uv", new THREE.Float32BufferAttribute(patch.uvs, 2));
      geometry.setIndex(patch.triangles);
      geometry.computeVertexNormals();
      const material = new THREE.MeshBasicMaterial({ map: texture, side: THREE.DoubleSide });
      this.surface.add(new THREE.Mesh(geometry, material));
    });
    this.surface.visible = true;
    this.points.visible = false;
    this.setPicking(false);
    this.fit();
  }

  resize() {
    const canvas = this.canvas;
    const width = canvas.clientWidth, height = canvas.clientHeight;
    if (!width || !height) return;
    this.camera.aspect = width / height;
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(width, height, false);
    this.render();
  }

  replace(object, geometry) {
    object.geometry.dispose();
    object.geometry = geometry;
  }

  setPoints(points, fit) {
    const positions = new Float32Array(points.length * 3);
    const colors = new Float32Array(points.length * 3);
    const tint = new THREE.Color();
    points.forEach(([x, y, z, confidence], index) => {
      positions.set([x, y, z], index * 3);
      tint.setHSL(0.48, 0.64, 0.25 + 0.45 * confidence);
      colors.set([tint.r, tint.g, tint.b], index * 3);
    });
    this.replace(this.points, new THREE.BufferGeometry()
      .setAttribute("position", new THREE.BufferAttribute(positions, 3))
      .setAttribute("color", new THREE.BufferAttribute(colors, 3)));
    this.clearMeasurement();
    if (fit) this.fit();
    else this.render();
  }

  setPath(samples) {
    const segments = [];
    let last = null;
    for (const sample of samples) {
      if (sample.source === "sensor_only") continue;
      const pose = sample.tracking === "TRACKING" ? sample.pose : null;
      const time = sample.capture_timestamp_ns ?? sample.timestamp_ns;
      if (last && pose && time >= last.time && time - last.time < 5e9) {
        segments.push(...last.xyz, ...pose.slice(0, 3));
      }
      last = pose ? { xyz: pose.slice(0, 3), time } : null;
    }
    this.replace(this.path, new THREE.BufferGeometry()
      .setAttribute("position", new THREE.Float32BufferAttribute(segments, 3)));
    this.render();
  }

  setPose(pose) {
    this.pose.visible = Array.isArray(pose) && pose.length === 7;
    if (this.pose.visible) {
      this.pose.position.set(...pose.slice(0, 3));
      this.pose.quaternion.set(...pose.slice(3)).normalize();
    }
    this.render();
  }

  fit() {
    const geometry = this.points.geometry;
    const center = new THREE.Vector3();
    let size = 2;
    if (this.surface.visible && this.surface.children.length) {
      const bounds = new THREE.Box3().setFromObject(this.surface);
      bounds.getCenter(center);
      size = Math.max(bounds.getSize(new THREE.Vector3()).length() / 2, 0.08);
    } else if (geometry.getAttribute("position")?.count) {
      geometry.computeBoundingSphere();
      center.copy(geometry.boundingSphere.center);
      size = Math.max(geometry.boundingSphere.radius, 0.08);
    } else if (this.pose.visible) {
      center.copy(this.pose.position);
    }
    this.controls.target.copy(center);
    const vertical = THREE.MathUtils.degToRad(this.camera.fov / 2);
    const horizontal = Math.atan(Math.tan(vertical) * this.camera.aspect);
    const distance = size * 1.15 / Math.sin(Math.min(vertical, horizontal));
    this.camera.position.copy(center).addScaledVector(DEFAULT_VIEW, distance);
    this.camera.near = Math.max(size / 10000, 0.001);
    this.camera.far = Math.max(distance * 100, 500);
    this.camera.updateProjectionMatrix();
    if (this.grid) {
      this.scene.remove(this.grid);
      this.grid.geometry.dispose();
      this.grid.material.dispose();
    }
    const gridSpan = Math.max(1, 2 * size);
    const step = 10 ** Math.floor(Math.log10(gridSpan / 10));
    const cells = Math.ceil(gridSpan / step / 2) * 2;
    this.grid = new THREE.GridHelper(cells * step, cells, 0x466371, 0x25424d);
    this.grid.position.set(Math.round(center.x / step) * step, 0, Math.round(center.z / step) * step);
    this.scene.add(this.grid);
    this.controls.update();
    this.render();
  }

  setPicking(enabled) {
    this.picking = enabled;
    this.clearMeasurement();
  }

  clearMeasurement() {
    this.picks = [];
    this.updateMeasurement();
  }

  updateMeasurement() {
    const coordinates = new THREE.Float32BufferAttribute(this.picks.flatMap((point) => point.toArray()), 3);
    this.replace(this.markers, new THREE.BufferGeometry().setAttribute("position", coordinates));
    this.replace(this.measureLine, new THREE.BufferGeometry().setAttribute("position", coordinates));
    this.status.textContent = this.picks.length === 2
      ? "Measured-point separation " + this.picks[0].distanceTo(this.picks[1]).toFixed(3) + " m"
      : (this.picking ? (this.picks.length ? "Select the second measured point." : "Select two measured points.") : "");
    this.render();
  }

  pick(event) {
    const positions = this.points.geometry.getAttribute("position");
    if (!positions?.count) return;
    const bounds = this.canvas.getBoundingClientRect();
    const projected = new THREE.Vector3();
    let nearest = 12 ** 2, depth = Infinity, selected = -1;
    for (let index = 0; index < positions.count; index += 1) {
      projected.fromBufferAttribute(positions, index).project(this.camera);
      if (projected.z < -1 || projected.z > 1) continue;
      const x = bounds.left + (projected.x + 1) * bounds.width / 2;
      const y = bounds.top + (1 - projected.y) * bounds.height / 2;
      const distance = (x - event.clientX) ** 2 + (y - event.clientY) ** 2;
      if (distance < nearest || (distance === nearest && projected.z < depth)) {
        nearest = distance;
        depth = projected.z;
        selected = index;
      }
    }
    if (selected < 0) {
      this.status.textContent = "No measured point near that position.";
      return;
    }
    if (this.picks.length === 2) this.picks = [];
    this.picks.push(new THREE.Vector3().fromBufferAttribute(positions, selected));
    this.updateMeasurement();
  }
}
