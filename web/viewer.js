// 部品の 3D 表示。Rocky の .glb（1 メッシュ・1 材質）だけを読む。
import * as THREE from 'three';
import { OrbitControls } from './vendor/three/OrbitControls.js';

function parseGlb(buffer) {
  const head = new DataView(buffer);
  if (head.getUint32(0, true) !== 0x46546c67) throw new Error('not a glb');
  const jsonLength = head.getUint32(12, true);
  const doc = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 20, jsonLength)));
  const bin = 20 + jsonLength + 8;
  const read = (i, Type, width) => {
    const a = doc.accessors[i];
    return new Type(buffer, bin + doc.bufferViews[a.bufferView].byteOffset, a.count * width);
  };
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(read(0, Float32Array, 3), 3));
  g.setAttribute('normal', new THREE.BufferAttribute(read(1, Float32Array, 3), 3));
  g.setIndex(new THREE.BufferAttribute(read(2, Uint32Array, 1), 1));
  g.computeBoundingBox();
  return { geometry: g, pbr: doc.materials[0].pbrMetallicRoughness };
}

export class Viewer {
  constructor(canvas) {
    this.canvas = canvas;
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
    this.renderer.localClippingEnabled = true;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x1a1d23);
    this.camera = new THREE.PerspectiveCamera(35, 1, 0.001, 100);
    this.camera.position.set(1, 0.8, 1.2);
    this.controls = new OrbitControls(this.camera, canvas);
    this.controls.addEventListener('change', () => this.draw());
    this.scene.add(new THREE.HemisphereLight(0xdfe8ff, 0x3a3530, 2.2));
    for (const [x, y, z, power] of [[2, 4, 3, 2.6], [-3, 2, -2, 1.2]]) {
      const light = new THREE.DirectionalLight(0xffffff, power);
      light.position.set(x, y, z);
      this.scene.add(light);
    }
    this.scene.environment = this.makeEnvironment();
    this.plane = new THREE.Plane(new THREE.Vector3(0, 0, -1), 0);
    this.group = new THREE.Group();
    this.scene.add(this.group);
    this.showEdges = true;
    this.cutting = false;
    this.cutAt = 0.5;
    this.showGrid = true;
    new ResizeObserver(() => this.resize()).observe(canvas);
    this.resize();
  }

  // 金属は映り込みが無いと黒く見えるので、明るい天井と暗い床だけの環境を作る。
  makeEnvironment() {
    const room = new THREE.Scene();
    const box = (color, w, h, d, x, y, z) => {
      const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), new THREE.MeshBasicMaterial({ color, side: THREE.DoubleSide }));
      m.position.set(x, y, z);
      room.add(m);
    };
    box(0x5a606c, 20, 20, 20, 0, 0, 0);
    box(0xffffff, 10, 0.1, 10, 0, 8, 0);
    box(0xdde6ff, 0.1, 8, 8, 9, 2, 0);
    box(0xfff0dd, 8, 8, 0.1, -2, 2, 9);
    const maker = new THREE.PMREMGenerator(this.renderer);
    const texture = maker.fromScene(room, 0.03).texture;
    maker.dispose();
    return texture;
  }

  clear() {
    for (const child of [...this.group.children]) {
      this.group.remove(child);
      child.geometry.dispose();
      child.material.dispose();
    }
    this.box = null;
  }

  show(buffer, keepView) {
    const { geometry, pbr } = parseGlb(buffer);
    this.clear();
    this.box = geometry.boundingBox.clone();
    const material = new THREE.MeshStandardMaterial({
      metalness: pbr.metallicFactor, roughness: pbr.roughnessFactor, side: THREE.DoubleSide,
      polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 });
    material.color.setRGB(...pbr.baseColorFactor.slice(0, 3));  // glTF の値は線形
    this.group.add(new THREE.Mesh(geometry, material));
    // 面ごとに頂点が分かれているので、同じ位置をまとめてから角を拾う。
    this.edgeLines = new THREE.LineSegments(new THREE.EdgesGeometry(geometry, 25), new THREE.LineBasicMaterial({ color: 0x0d0f13 }));
    this.group.add(this.edgeLines);
    const size = this.box.getSize(new THREE.Vector3());
    const cell = 10 ** Math.ceil(Math.log10(Math.max(size.x, size.z) / 10));
    this.grid = new THREE.GridHelper(cell * 20, 20, 0x4a5262, 0x2c313b);
    this.grid.position.y = this.box.min.y - size.y * 0.001;
    this.group.add(this.grid);
    this.apply();
    if (!keepView) this.look('iso');
    this.draw();
  }

  apply() {
    if (!this.box) return;
    this.edgeLines.visible = this.showEdges;
    this.grid.visible = this.showGrid;
    // 手前（+Z）を切り取る。
    this.plane.constant = this.box.min.z + (this.box.max.z - this.box.min.z) * this.cutAt;
    for (const child of this.group.children) {
      if (child !== this.grid) child.material.clippingPlanes = this.cutting ? [this.plane] : [];
    }
    this.draw();
  }

  look(name) {
    if (!this.box) return;
    const dir = { iso: [1, 0.8, 1.2], front: [0, 0, 1], right: [1, 0, 0], top: [0, 1, 0.0001] }[name];
    this.frame(new THREE.Vector3(...dir));
  }

  fit() { if (this.box) this.frame(this.camera.position.clone().sub(this.controls.target)); }

  frame(direction) {
    const center = this.box.getCenter(new THREE.Vector3());
    const radius = this.box.getSize(new THREE.Vector3()).length() / 2;
    const half = THREE.MathUtils.degToRad(this.camera.fov / 2);
    const narrow = Math.min(half, Math.atan(Math.tan(half) * this.camera.aspect));
    const distance = radius / Math.sin(narrow) * 1.08;
    this.camera.near = radius / 100;
    this.camera.far = radius * 400;
    this.camera.updateProjectionMatrix();
    this.controls.target.copy(center);
    this.camera.position.copy(center).addScaledVector(direction.normalize(), distance);
    this.controls.minDistance = radius * 0.1;
    this.controls.maxDistance = radius * 60;
    this.controls.update();
    this.draw();
  }

  resize() {
    const w = this.canvas.clientWidth, h = this.canvas.clientHeight;
    if (!w || !h) return;
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    this.draw();
  }

  // 動いたときだけ描く（止まっている部品のために GPU を回さない）。
  draw() {
    if (this.queued) return;
    this.queued = true;
    requestAnimationFrame(() => { this.queued = false; this.renderer.render(this.scene, this.camera); });
  }
}
