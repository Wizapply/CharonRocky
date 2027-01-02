// 部品の 3D 表示。Rocky の .glb（1 メッシュ・1 材質）だけを読む。
// 画面の座標は m で Y が上。図面（CAD）の座標は mm で Z が上。(x, y, z) mm = 画面の (x, z, -y) / 1000。
import * as THREE from 'three';
import { OrbitControls } from './vendor/three/OrbitControls.js';

const V = (...v) => new THREE.Vector3(...v);
export const toWorld = (p) => V(p[0] / 1000, p[2] / 1000, -p[1] / 1000);
export const toCad = (v) => [v.x * 1000, -v.z * 1000, v.y * 1000];
const CAD = new THREE.Matrix4().set(0.001, 0, 0, 0, 0, 0, 0.001, 0, 0, -0.001, 0, 0, 0, 0, 0, 1);
const UNCAD = CAD.clone().invert();
const BLANK = new THREE.Box3(V(-0.06, 0, -0.06), V(0.06, 0.06, 0.06));  // 何もない図面で見る範囲
const known = new WeakMap();  // .glb → 読み終えた形。同じ部品を何度も読まない

function parse(buffer) {
  if (!known.has(buffer)) {
    const { geometry, pbr } = parseGlb(buffer);
    // 面ごとに頂点が分かれているので、同じ位置をまとめてから角を拾う。
    known.set(buffer, { geometry, pbr, edges: new THREE.EdgesGeometry(geometry, 25) });
  }
  return known.get(buffer);
}

// 部品の形 { geometry, pbr, edges }。item は { buffer: .glb } か { shape: 画面で作った仮の形 }。pbr があれば、材質はそちら
const shapeOf = (item) => { const s = item.shape || parse(item.buffer); return item.pbr ? { ...s, pbr: item.pbr } : s; };

// ---- 返事を待たずに見せる形（guess.js）のための計算 -------------------------------------
export const worldMatrix = (m) => CAD.clone().multiply(m).multiply(UNCAD);  // 図面の座標の動きを、画面の座標の動きにする

export function madeShape(e) {  // 命令（BOX など）の仮の形
  const geometry = solidGeometry(e);
  if (!geometry) return null;
  geometry.applyMatrix4(CAD);
  if (!geometry.index) geometry.setIndex([...Array(geometry.attributes.position.count).keys()]);
  geometry.computeBoundingBox();
  return { geometry, edges: new THREE.EdgesGeometry(geometry, 25) };
}

export function volumeOf(item) {  // 三角形から求めた体積 (mm³)
  const { geometry } = item.geometry ? item : shapeOf(item), at = geometry.attributes.position, index = geometry.index.array, a = V(), b = V(), c = V();
  let sum = 0;
  for (let i = 0; i < index.length; i += 3) sum += a.fromBufferAttribute(at, index[i]).dot(b.fromBufferAttribute(at, index[i + 1]).cross(c.fromBufferAttribute(at, index[i + 2])));
  return Math.abs(sum / 6 * (item.matrix?.determinant() ?? 1)) * 1e9;
}

export function span(item) {  // 図面の座標での外形 { min, size }
  const { geometry } = shapeOf(item), m = item.matrix, box = new THREE.Box3();
  const square = !m || [0, 1, 2].every((c) => [0, 1, 2].filter((r) => Math.abs(m.elements[c * 4 + r]) > 1e-9).length === 1);
  if (square) { box.copy(geometry.boundingBox); if (m) box.applyMatrix4(m); } else {  // 斜めに回した物は、角の箱では大きくなりすぎる
    const at = geometry.attributes.position, p = V();
    for (let i = 0; i < at.count; i++) box.expandByPoint(p.fromBufferAttribute(at, i).applyMatrix4(m));
  }
  const a = toCad(box.min), b = toCad(box.max);
  return { min: [a[0], b[1], a[2]], size: [b[0] - a[0], a[1] - b[1], b[2] - a[2]] };
}

// 三角形ごとの、面の番号。頂点を共有している三角形は同じ面（.glb は面ごとに頂点が分かれている）。
function facesOf(geometry) {
  if (geometry.userData.faces) return geometry.userData.faces;
  const index = geometry.index.array, root = new Uint32Array(geometry.attributes.position.count).map((_, i) => i);
  const find = (i) => { while (root[i] !== i) i = root[i] = root[root[i]]; return i; };
  for (let i = 0; i < index.length; i += 3) { root[find(index[i + 1])] = find(index[i]); root[find(index[i + 2])] = find(index[i]); }
  return geometry.userData.faces = Uint32Array.from({ length: index.length / 3 }, (_, i) => find(index[i * 3]));
}

// 輪郭の線分を、角から角までの辺にまとめる。[{ points: [Vector3], closed }]
function chainsOf(edges) {
  if (edges.userData.chains) return edges.userData.chains;
  const at = edges.attributes.position, n = at.count / 2, ends = new Map(), used = new Uint8Array(n);
  const point = (i) => V().fromBufferAttribute(at, i);
  const name = (v) => Math.round(v.x * 1e6) + ',' + Math.round(v.y * 1e6) + ',' + Math.round(v.z * 1e6);
  const names = Array.from({ length: n * 2 }, (_, i) => name(point(i)));
  names.forEach((k, i) => { if (ends.has(k)) ends.get(k).push(i); else ends.set(k, [i]); });
  const walk = (from) => {  // 線分の端 from から先へ、曲がりがなだらかな間たどる
    const points = [];
    for (let i = from; ;) {
      const here = ends.get(names[i]);
      const next = here.length === 2 ? here.find((k) => k >> 1 !== i >> 1) : undefined;
      if (next === undefined || used[next >> 1]) return points;
      if (point(i).sub(point(i ^ 1)).normalize().dot(point(next ^ 1).sub(point(next)).normalize()) < 0.85) return points;
      used[next >> 1] = 1;
      points.push(point(next ^ 1));
      i = next ^ 1;
    }
  };
  const chains = [];
  for (let s = 0; s < n; s++) {
    if (used[s]) continue;
    used[s] = 1;
    const ahead = walk(s * 2 + 1), back = walk(s * 2);
    const points = [...back.reverse(), point(s * 2), point(s * 2 + 1), ...ahead];
    chains.push({ points, closed: points.length > 3 && points[0].distanceTo(points.at(-1)) < 2e-6 });
  }
  return edges.userData.chains = chains;
}

// 作図で吸い付く点（角、直線の中点、円の中心）。
function snapsOf(edges) {
  if (edges.userData.snaps) return edges.userData.snaps;
  const found = [];
  for (const { points, closed } of chainsOf(edges)) {
    const first = points[0], last = points.at(-1);
    if (closed) {
      const center = points.slice(1).reduce((a, p) => a.add(p), V()).divideScalar(points.length - 1);
      const r = points.map((p) => p.distanceTo(center));
      if (points.length > 8 && Math.max(...r) - Math.min(...r) < Math.max(...r) * 0.03) found.push({ kind: '中心', at: center });
      continue;
    }
    found.push({ kind: '端点', at: first }, { kind: '端点', at: last });
    const length = first.distanceTo(last);
    if (points.every((p) => p.distanceTo(first) + p.distanceTo(last) < length * 1.00001 + 1e-7)) found.push({ kind: '中点', at: first.clone().lerp(last, 0.5) });
  }
  return edges.userData.snaps = found;
}

// 面の頂点から、平らか、円筒か、ほかの曲面かを見分ける。図面の座標で { shape, normal か r・axis・center・hole }
function kindOf(points, normals) {
  const n0 = normals[0], far = normals.reduce((a, n) => n.dot(n0) < a.dot(n0) ? n : a, n0);
  if (far.dot(n0) > 1 - 1e-5) return { shape: 'plane' };
  const turned = normals.reduce((a, n) => n.clone().cross(n0).lengthSq() > a.clone().cross(n0).lengthSq() ? n : a, n0);
  const axis = turned.clone().cross(n0).normalize(), flat = (v) => v.clone().addScaledVector(axis, -v.dot(axis));
  if (normals.some((n) => Math.abs(n.dot(axis)) > 2e-3)) return { shape: 'curve' };
  // 頂点は円筒にきっちり載っているが、向きは三角形でならしてあり少しずれる。だから円は頂点に当てはめ、向きは穴かどうかだけに使う。
  const u = flat(n0).normalize(), v = axis.clone().cross(u), o = points[0], spots = points.map((p) => { const d = p.clone().sub(o); return [d.dot(u), d.dot(v)]; });
  const sum = (f) => spots.reduce((s, [x, y]) => s + f(x, y), 0) / spots.length, mx = sum((x) => x), my = sum((x, y) => y);
  const xx = sum((x) => (x - mx) ** 2), yy = sum((x, y) => (y - my) ** 2), xy = sum((x, y) => (x - mx) * (y - my)), det = xx * yy - xy * xy;
  if (!(det > 1e-9 * (xx + yy) ** 2)) return { shape: 'curve' };
  const zx = sum((x, y) => (x - mx) * ((x - mx) ** 2 + (y - my) ** 2)) / 2, zy = sum((x, y) => (y - my) * ((x - mx) ** 2 + (y - my) ** 2)) / 2;
  const cx = mx + (zx * yy - zy * xy) / det, cy = my + (zy * xx - zx * xy) / det, far2 = spots.map(([x, y]) => Math.hypot(x - cx, y - cy)), r0 = far2.reduce((s, d) => s + d, 0) / far2.length;
  if (far2.some((d) => Math.abs(d - r0) > Math.max(r0 * 0.005, 1e-6))) return { shape: 'curve' };
  const center = flat(o.clone().addScaledVector(u, cx).addScaledVector(v, cy)), out = normals.map((n, k) => n.dot(flat(points[k]).sub(center)) / r0), r = out[0] < 0 ? -r0 : r0;
  if (out.some((d) => d * Math.sign(r) < 0.97)) return { shape: 'curve' };
  const along = points.map((p) => p.dot(axis)), middle = (Math.min(...along) + Math.max(...along)) / 2;
  return { shape: 'cylinder', r: Math.abs(r) * 1000, hole: r < 0, axis: way(axis), center: toCad(center.addScaledVector(axis, middle)) };
}
const way = (v) => { const a = [v.x, -v.z, v.y], big = a.reduce((x, y) => Math.abs(y) > Math.abs(x) + 1e-6 ? y : x); return a.map((c) => +(big < 0 ? -c : c).toFixed(6) + 0); };
const spanOf = (points) => { const all = points.map(toCad); return { low: [0, 1, 2].map((i) => Math.min(...all.map((p) => p[i]))), high: [0, 1, 2].map((i) => Math.max(...all.map((p) => p[i]))) }; };

// 平面 plane で切った線（切り口の輪郭）を、out に線分で足す。
function sliceInto(out, mesh, plane) {
  const local = plane.clone().applyMatrix4(mesh.matrix.clone().invert()), { x, y, z } = local.normal, w = local.constant;
  const at = mesh.geometry.attributes.position.array, index = mesh.geometry.index.array, far = new Float32Array(at.length / 3), p = V();
  for (let i = 0; i < far.length; i++) far[i] = at[i * 3] * x + at[i * 3 + 1] * y + at[i * 3 + 2] * z + w;
  const cross = (a, b) => {
    const t = far[a] / (far[a] - far[b]);
    p.set(...[0, 1, 2].map((k) => at[a * 3 + k] + (at[b * 3 + k] - at[a * 3 + k]) * t)).applyMatrix4(mesh.matrix);
    out.push(p.x, p.y, p.z);
  };
  for (let i = 0; i < index.length; i += 3) {
    const a = index[i], b = index[i + 1], c = index[i + 2], sa = far[a] >= 0, sb = far[b] >= 0, sc = far[c] >= 0;
    if (sa === sb && sb === sc) continue;
    if (sa !== sb) cross(a, b);
    if (sb !== sc) cross(b, c);
    if (sc !== sa) cross(c, a);
  }
}

// 切り口を塗るための型。切った後に残る側の、裏の面を足し、表の面を引くと、0 でない所が中身になる。
const counter = (side, op, plane) => new THREE.MeshBasicMaterial({ side, colorWrite: false, depthWrite: false, depthTest: false, clippingPlanes: [plane],
  stencilWrite: true, stencilFunc: THREE.AlwaysStencilFunc, stencilFail: op, stencilZFail: op, stencilZPass: op });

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
    this.renderer = new THREE.WebGLRenderer({ canvas, antialias: true, stencil: true });
    this.renderer.localClippingEnabled = true;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping;
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color(0x1a1d23);
    this.camera = new THREE.PerspectiveCamera(35, 1, 0.001, 100);
    this.camera.position.set(1, 0.8, 1.2);
    this.lenses = { perspective: this.camera, ortho: new THREE.OrthographicCamera() };
    this.radius = 0.1;     // 見ている物の大きさ (m)
    this.controls = new OrbitControls(this.camera, canvas);
    this.controls.mouseButtons = { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.PAN, RIGHT: THREE.MOUSE.PAN };
    this.controls.zoomToCursor = true;
    this.controls.addEventListener('change', () => this.draw());
    this.ray = new THREE.Raycaster();
    this.parts = new Map();
    this.rest = null;      // 離したり動かしたりする前の、全体の外形。box は今の見た目の外形
    this.spread = 0;       // 分解表示。0 はそのまま、1 は全部離す
    this.away = null;      // 部品の名前 → 離す向きと量（m）。away() で決める
    this.pose = null;      // 部品の名前 → 動く機械の、今の位置からの動き（画面の座標の Matrix4）
    this.drawing = false;  // 作図中は、格子を高さ 0 に置き、軸を出す
    this.scene.add(new THREE.HemisphereLight(0xdfe8ff, 0x3a3530, 2.2));
    for (const [x, y, z, power] of [[2, 4, 3, 2.6], [-3, 2, -2, 1.2]]) {
      const light = new THREE.DirectionalLight(0xffffff, power);
      light.position.set(x, y, z);
      this.scene.add(light);
    }
    this.scene.environment = this.makeEnvironment();
    this.plane = new THREE.Plane(new THREE.Vector3(0, 0, -1), 0);  // 向いている側が残る
    this.group = new THREE.Group();
    this.caps = new THREE.Group();    // 切り口
    this.scene.add(this.group, this.caps);
    this.counters = [counter(THREE.BackSide, THREE.IncrementWrapStencilOp, this.plane), counter(THREE.FrontSide, THREE.DecrementWrapStencilOp, this.plane)];
    this.sheet = new THREE.PlaneGeometry(1, 1);
    this.outline = new THREE.LineSegments(new THREE.BufferGeometry(), new THREE.LineBasicMaterial({ color: 0x0d0f13 }));
    this.outline.frustumCulled = false;
    this.outline.renderOrder = 1e5;
    this.scene.add(this.outline);
    this.showEdges = true;
    this.xray = false;      // 全部を半透明にする
    this.opacity = 0.22;
    // 断面。axis は図面の軸、at はその軸の位置 (mm。null は真ん中)、flip は残す側を逆に、only は切り口だけを見せる
    this.cut = { on: false, axis: 'y', at: { x: null, y: null, z: null }, flip: false, only: false };
    this.showGrid = true;
    this.hints = new THREE.Group();   // 選んだ面や辺
    this.ghost = new THREE.Group();   // 作る前の下見。中の座標は図面（mm、Z が上）
    this.ghost.matrixAutoUpdate = false;
    this.ghost.matrix.copy(CAD);
    this.pins = new THREE.Group();    // AI に直してほしい所として指した面や辺。部品に付いて動く
    this.scene.add(this.hints, this.ghost, this.pins);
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

  clear() { this.show([]); }

  // items は部品ごとの { name, buffer か shape, key, matrix, tint, span }。tint は色の番号（無ければ並び順）。matrix は画面の座標の THREE.Matrix4（無ければ、もう揃っている）。
  // span は図面の座標での外形。key（中身の印）が前と同じ部品は作り直さず、置き場所だけを変える。
  show(items, keepView) {
    const before = this.parts;
    this.parts = new Map();
    this.rest = items.length ? new THREE.Box3() : null;
    items.forEach((item, i) => {
      let p = before.get(item.name);
      if (p && item.key && p.key === item.key) before.delete(item.name);
      else {
        const { geometry, pbr, edges } = shapeOf(item);
        const material = new THREE.MeshStandardMaterial({
          metalness: pbr.metallicFactor, roughness: pbr.roughnessFactor, side: THREE.DoubleSide,
          polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 });
        p = { name: item.name, key: item.key, pbr, state: p?.state || 0, mesh: new THREE.Mesh(geometry, material), lines: new THREE.LineSegments(edges, new THREE.LineBasicMaterial({ color: 0x0d0f13 })) };
        for (const o of [p.mesh, p.lines]) {
          o.matrixAutoUpdate = false;
          this.group.add(o);
        }
        p.mesh.userData.part = p;
      }
      const at = item.matrix || new THREE.Matrix4();
      p.home = at;
      p.rest = item.span ? new THREE.Box3().setFromPoints([toWorld(item.span.min), toWorld(item.span.min.map((v, k) => v + item.span.size[k]))]) : p.mesh.geometry.boundingBox.clone().applyMatrix4(at);
      p.mesh.material.color.setRGB(...p.pbr.baseColorFactor.slice(0, 3));  // glTF の値は線形
      const tint = item.tint ?? i;
      if (tint) p.mesh.material.color.lerp(new THREE.Color().setHSL(tint * 0.382 % 1, 0.6, 0.5), items.length > 6 ? 0.25 : 0.45);  // 材質が同じ部品どうしを見分ける
      this.parts.set(item.name, p);
      this.rest.union(p.rest);
    });
    const used = new Set([...this.parts.values()].flatMap((p) => [p.mesh.geometry, p.lines.geometry]));
    for (const p of before.values()) {
      for (const o of [p.mesh, p.lines]) { this.group.remove(o); if (!used.has(o.geometry)) o.geometry.dispose(); o.material.dispose(); }  // 形は、また使えば送り直される
      if (p.caps) { this.caps.remove(...p.caps); p.caps[2].material.dispose(); }
    }
    this.away = null;
    this.arrange();
    this.makeGrid();
    this.apply();
    if (!keepView) this.look('iso');
    this.draw();
  }

  // 部品を、図面の位置から、離した所（分解表示）と動かした所（pose）へ置く。図面の座標は変わらない
  arrange() {
    if (this.spread && !this.away) this.away = this.onSpread?.([...this.parts.values()]) || new Map();
    this.box = this.parts.size ? new THREE.Box3() : null;
    for (const p of this.parts.values()) {
      const off = this.spread && this.away.get(p.name), move = this.pose?.get(p.name);
      p.shift = off || move ? (move ? move.clone() : new THREE.Matrix4()) : null;
      if (off) p.shift.premultiply(new THREE.Matrix4().makeTranslation(off.x * this.spread, off.y * this.spread, off.z * this.spread));
      const at = p.shift ? p.shift.clone().multiply(p.home) : p.home;
      if (!p.box || !p.mesh.matrix.equals(at)) for (const o of [p.mesh, p.lines, ...(p.caps || []).slice(0, 2)]) { o.matrix.copy(at); o.updateMatrixWorld(true); }
      p.box = p.shift ? p.rest.clone().applyMatrix4(p.shift) : p.rest;
      this.box.union(p.box);
    }
    for (const o of this.pins.children) { const p = this.parts.get(o.userData.part); o.visible = !!p; if (p) { o.matrix.copy(p.mesh.matrix); o.updateMatrixWorld(true); } }
  }

  setSpread(v) { this.spread = v; this.arrange(); this.apply(); }
  setPose(pose) { this.pose = pose; this.arrange(); this.apply(); }
  still() { return !this.spread && !this.pose; }
  home(point, part) { return part.shift ? point.clone().applyMatrix4(part.shift.clone().invert()) : point; }  // 見えている点の、図面での点

  makeGrid() {
    if (this.grid) { this.scene.remove(this.grid); this.grid.traverse((o) => { o.geometry?.dispose(); o.material?.dispose(); }); }
    this.grid = new THREE.Group();
    const size = (this.rest || BLANK).getSize(V());
    const cell = this.drawing ? Math.max(0.01, 10 ** Math.ceil(Math.log10(Math.max(size.x, size.z) / 20))) : 10 ** Math.ceil(Math.log10(Math.max(size.x, size.z) / 10));
    const n = this.drawing ? 40 : 20, half = cell * n / 2;
    this.grid.add(new THREE.GridHelper(cell * n, n, 0x4a5262, 0x2c313b));
    if (this.drawing) {
      const lift = cell * 0.004;  // 格子と同じ高さだと、ちらつく
      this.grid.add(new THREE.GridHelper(cell * n, n / 10 * 2, 0x3c4452, 0x3c4452));
      for (const [color, to] of [[0xb04848, V(half, lift, 0)], [0x4c9a55, V(0, lift, -half)]]) {  // X は赤、Y は緑
        this.grid.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints([V(0, lift, 0), to]), new THREE.LineBasicMaterial({ color })));
      }
    } else this.grid.position.y = this.rest ? this.rest.min.y - size.y * 0.001 : 0;
    this.scene.add(this.grid);
  }

  apply() {
    if (!this.grid) return;
    const { on, only } = this.cut;
    this.grid.visible = this.showGrid && !(on && only && !this.xray);  // 格子の線が、切り口の画像に重なる
    if (on) this.setPlane();
    for (const p of this.parts.values()) {  // state: 0 表示、1 半透明、2 非表示
      const { mesh, lines, state } = p, clear = state === 1 || this.xray;
      mesh.visible = state < 2 && (!on || !only || clear);  // 切り口だけのときも、半透明の物は全体を薄く見せる
      lines.visible = mesh.visible && this.showEdges;
      for (const [m, opacity] of [[mesh.material, this.opacity], [lines.material, Math.min(1, this.opacity * 1.6)]]) {
        if (m.transparent !== clear) { m.transparent = clear; m.needsUpdate = true; }
        m.opacity = clear ? opacity : 1;
        m.depthWrite = !clear;
        m.clippingPlanes = on && !only ? [this.plane] : [];
      }
    }
    this.makeCaps();
    this.draw();
    this.onCut?.();
  }

  // ---- 断面 -----------------------------------------------------------------
  cutRange() {  // 今の向きで動かせる範囲 (mm)
    const box = this.box || BLANK, a = toCad(box.min), b = toCad(box.max), i = 'xyz'.indexOf(this.cut.axis);
    return [Math.min(a[i], b[i]), Math.max(a[i], b[i])];
  }

  cutAt() {  // 切る位置 (mm)。決めていない間と、ほかの図面へ移って範囲を外れたときは、真ん中
    const { axis, at } = this.cut, [low, high] = this.cutRange();
    if (at[axis] !== null && (at[axis] < low || at[axis] > high)) at[axis] = null;
    return at[axis] ?? (low + high) / 2;
  }

  setPlane() {  // 斜めから見た手前（X と Z は大きい側、Y は小さい側）を取り除く
    const { axis, flip } = this.cut, at = this.cutAt();
    this.plane.setFromNormalAndCoplanarPoint({ x: V(-1, 0, 0), y: V(0, 0, -1), z: V(0, -1, 0) }[axis], toWorld([0, 0, 0].map((_, i) => 'xyz'[i] === axis ? at : 0)));
    if (flip) this.plane.negate();
    this.plane.constant -= this.radius * 2e-5;  // 面とぴったり重なる位置だと、切り口がちらつく
  }

  setCut(change) { Object.assign(this.cut, change); this.apply(); }

  // 部品ごとに、残る側の面を数えて切り口を塗る。輪郭は線で重ねる
  makeCaps() {
    const lines = [], { on } = this.cut, turn = new THREE.Quaternion().setFromUnitVectors(V(0, 0, 1), this.plane.normal), size = this.radius * 4;
    let order = 1;
    for (const p of this.parts.values()) {
      const show = on && p.state < 2 && p.box.intersectsPlane(this.plane);
      if (show && !p.caps) {
        const [back, front] = this.counters.map((m) => new THREE.Mesh(p.mesh.geometry, m));
        const cap = new THREE.Mesh(this.sheet, new THREE.MeshBasicMaterial({ side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1,
          stencilWrite: true, stencilRef: 0, stencilFunc: THREE.NotEqualStencilFunc, stencilFail: THREE.ZeroStencilOp, stencilZFail: THREE.ZeroStencilOp, stencilZPass: THREE.ZeroStencilOp }));
        cap.onAfterRender = (renderer) => renderer.clearStencil();
        p.caps = [back, front, cap];
        for (const o of p.caps) { o.matrixAutoUpdate = false; o.frustumCulled = false; }
        for (const o of [back, front]) { o.matrix.copy(p.mesh.matrix); o.updateMatrixWorld(true); }
        this.caps.add(...p.caps);
      }
      for (const o of p.caps || []) o.visible = show;
      if (!show) continue;
      const [back, front, cap] = p.caps;
      back.renderOrder = front.renderOrder = order++;
      cap.renderOrder = order++;
      cap.matrix.compose(this.plane.projectPoint((this.box || BLANK).getCenter(V()), V()), turn, V(size, size, 1));
      cap.updateMatrixWorld(true);
      this.tintCap(p);
      sliceInto(lines, p.mesh, this.plane);
    }
    this.outline.visible = on;
    this.outline.geometry.dispose();
    this.outline.geometry = new THREE.BufferGeometry().setAttribute('position', new THREE.Float32BufferAttribute(lines, 3));
  }

  tintCap(p) { if (p.caps) p.caps[2].material.color.copy(p.mesh.material.color).lerp(new THREE.Color(0x3f8fe8), p.picked ? 0.7 : 0); }

  gone(point) { return this.cut.on && !this.cut.only && this.plane.distanceToPoint(point) < 0; }  // 切り取って見えない所

  hitCap() {  // 視線が切り口に当たるか。当たった点より先で、面を奇数回抜ける部品の中にいる
    const { ray } = this.ray, { on, only } = this.cut;
    if (!on || !only && this.plane.distanceToPoint(ray.origin) >= 0) return null;
    const at = ray.intersectPlane(this.plane, V());
    if (!at) return null;
    const count = new Map(), meshes = [...this.parts.values()].filter((p) => p.state < 2 && p.box.containsPoint(at)).map((p) => p.mesh);
    for (const h of new THREE.Raycaster(at, ray.direction).intersectObjects(meshes, false)) count.set(h.object, (count.get(h.object) || 0) + 1);
    const object = meshes.find((m) => count.get(m) % 2);
    return object ? { object, point: at, distance: at.distanceTo(ray.origin), face: null } : null;
  }

  glow(names, hover) {  // 選んだ部品と、指している部品を光らせる（どちらも名前の Set）
    for (const p of this.parts.values()) {
      const on = p.picked = names.has(p.name);
      this.tintCap(p);
      p.mesh.material.emissive.setHex(on ? 0x1c5fae : hover.has(p.name) ? 0x26384f : 0);
      p.lines.material.color.setHex(on ? 0x8cc4ff : 0x0d0f13);
    }
    this.draw();
  }

  // ---- 指している物 ----------------------------------------------------------
  aim(x, y) {  // x, y は canvas の中の画素
    this.camera.updateMatrixWorld();
    this.ray.setFromCamera(new THREE.Vector2(x / this.canvas.clientWidth * 2 - 1, 1 - y / this.canvas.clientHeight * 2), this.camera);
    return this.ray.ray;
  }

  screen(v) {
    const p = v.clone().project(this.camera);
    return [(p.x + 1) / 2 * this.canvas.clientWidth, (1 - p.y) / 2 * this.canvas.clientHeight, p.z];
  }

  hit(x, y) {
    this.aim(x, y);
    const cap = this.hitCap();
    if (cap || this.cut.on && this.cut.only && !this.xray) return cap;
    const meshes = [...this.parts.values()].filter((p) => p.state < 2).map((p) => p.mesh);
    const found = this.ray.intersectObjects(meshes, false).filter((h) => !this.gone(h.point));
    return found.find((h) => h.object.userData.part.state === 0) || found[0] || null;
  }

  // { part, point, normal, mesh }。point と normal は図面の座標
  pickFace(x, y) {
    const h = this.hit(x, y);
    if (!h?.face) return null;  // 切り口は、部品の面ではない
    const part = h.object.userData.part, flip = h.face.normal.clone().transformDirection(part.mesh.matrix).dot(this.ray.ray.direction) > 0;
    const normal = h.face.normal.clone().transformDirection(part.home);
    if (flip) normal.negate();
    const faces = facesOf(part.mesh.geometry), all = part.mesh.geometry.index.array, index = [];
    faces.forEach((f, i) => { if (f === faces[h.faceIndex]) index.push(all[i * 3], all[i * 3 + 1], all[i * 3 + 2]); });
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', part.mesh.geometry.attributes.position);
    g.setIndex(index);
    return { part: part.name, point: toCad(this.home(h.point, part)), normal: [normal.x, -normal.z, normal.y], geometry: g, matrix: part.mesh.matrix, world: h.point };
  }

  near(x, y) {  // 指している所の近くにある部品
    const found = new Map();
    for (const [dx, dy] of [[0, 0], [9, 0], [-9, 0], [0, 9], [0, -9]]) {
      const h = this.hit(x + dx, y + dy);
      if (h) found.set(h.object.userData.part, Math.min(h.distance, found.get(h.object.userData.part) ?? Infinity));
    }
    return found;
  }

  // { part, point, points }。point は辺の上の点（図面の座標）
  pickEdge(x, y) {
    let best = null;
    const near = this.near(x, y), { origin, direction } = this.aim(x, y), flat = this.camera.isOrthographicCamera;
    for (const [part, depth] of near) {
      const m = part.lines.matrix;
      for (const chain of chainsOf(part.lines.geometry)) {
        let a = null, from = null;
        for (const p of chain.points) {
          const to = p.clone().applyMatrix4(m), b = this.screen(to);
          if (a) {
            const dx = b[0] - a[0], dy = b[1] - a[1], t = Math.min(0.9, Math.max(0.1, ((x - a[0]) * dx + (y - a[1]) * dy) / (dx * dx + dy * dy || 1)));
            const far = Math.hypot(a[0] + dx * t - x, a[1] + dy * t - y);
            if (far < 12) {
              const point = from.clone().lerp(to, t), deep = flat ? point.clone().sub(origin).dot(direction) : origin.distanceTo(point);
              if (this.gone(point)) { a = b; from = to; continue; }
              const score = far + (deep > depth + this.radius * 0.014 ? 8 : 0);  // 裏側の辺は後回し
              if (!best || score < best.score) best = { score, part: part.name, point: toCad(this.home(point, part)), points: chain.points.map((q) => q.clone().applyMatrix4(m)), chain };
            }
          }
          a = b;
          from = to;
        }
      }
    }
    return best;
  }

  // 近くの角・中点・中心 { kind, point }
  pickSnap(x, y) {
    let best = null;
    for (const part of this.near(x, y).keys()) {
      for (const s of snapsOf(part.lines.geometry)) {
        const at = s.at.clone().applyMatrix4(part.lines.matrix), [sx, sy] = this.screen(at), far = Math.hypot(sx - x, sy - y);
        if (far < 11 && !this.gone(at) && (!best || far < best.far)) best = { far, kind: s.kind, point: toCad(this.home(at, part)), x: sx, y: sy };
      }
    }
    return best;
  }

  // AI に「ここ」と伝える所。近くに辺があれば辺、無ければ面、切り口なら部品。whole なら部品ごと。
  // { data: サーバーへ送る物（rocky/pick.py）, part, geometry か points（部品の座標）, at: 印を付ける点（部品の座標） }
  pickSpot(x, y, whole) {
    const edge = !whole && this.pickEdge(x, y);
    const face = whole || edge && edge.score < 7 ? null : this.pickFace(x, y);
    const name = edge && !face && edge.score < 7 ? edge.part : face?.part || this.hit(x, y)?.object.userData.part.name;
    if (!name) return null;
    const p = this.parts.get(name);
    if (!face && !(edge && edge.score < 7)) return this.spotOf(p);
    const inside = (v) => toWorld(v).applyMatrix4(p.home.clone().invert());
    if (face) {
      const at = face.geometry.attributes.position, n = p.mesh.geometry.attributes.normal, used = [...new Set(face.geometry.index.array)];
      const points = used.map((i) => V().fromBufferAttribute(at, i).applyMatrix4(p.home)), normals = used.map((i) => V().fromBufferAttribute(n, i).transformDirection(p.home));
      return { part: name, geometry: face.geometry, at: inside(face.point), data: { kind: 'face', part: name, at: face.point, normal: face.normal, ...kindOf(points, normals), ...spanOf(points) } };
    }
    const { points, closed } = edge.chain, here = points.map((q) => q.clone().applyMatrix4(p.home));
    const center = here.slice(1).reduce((a, q) => a.add(q), V()).divideScalar(here.length - 1), r = here.map((q) => q.distanceTo(center)), big = Math.max(...r);
    const round = closed && here.length > 8 && big - Math.min(...r) < big * 0.03;
    return { part: name, points, at: inside(edge.point), data: { kind: 'edge', part: name, at: edge.point, shape: round ? 'circle' : here.length === 2 ? 'line' : 'curve', ...(round ? { r: big * 1000, center: toCad(center) } : {}), ...spanOf(here) } };
  }

  spotOf(p) {  // 部品ごと指したとき
    const { min, max } = p.rest, a = toCad(min), b = toCad(max);
    return { part: p.name, geometry: p.mesh.geometry, at: p.mesh.geometry.boundingBox.getCenter(V()), data: { kind: 'part', part: p.name, low: [a[0], b[1], a[2]], high: [b[0], a[1], b[2]] } };
  }

  // 指した所に、印を付けたままにする。list は pickSpot の返す物
  pin(list) {
    this.empty(this.pins);
    for (const s of list) {
      const o = s.geometry ? new THREE.Mesh(s.geometry, new THREE.MeshBasicMaterial({ color: 0xff9a3c, transparent: true, opacity: 0.4, depthWrite: false, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2 }))
        : new THREE.Line(new THREE.BufferGeometry().setFromPoints(s.points), new THREE.LineBasicMaterial({ color: 0xffb35c, depthTest: false, transparent: true }));
      o.userData = { part: s.part, shared: !!s.geometry };
      o.matrixAutoUpdate = false;
      this.pins.add(o);
    }
    this.arrange();
    this.draw();
  }

  // 視線が、図面の平面（point を通り、axis に垂直）と交わる点
  onPlane(x, y, point, axis) {
    const n = { x: V(1, 0, 0), y: V(0, 0, -1), z: V(0, 1, 0) }[axis];
    const at = this.aim(x, y).intersectPlane(new THREE.Plane().setFromNormalAndCoplanarPoint(n, toWorld(point)), V());
    return at && at.distanceTo(this.controls.target) < 200 ? toCad(at) : null;
  }

  // 図面の point から direction へ伸びる線の上で、視線に最も近い所までの距離 (mm)
  along(x, y, point, direction) {
    const ray = this.aim(x, y), o = toWorld(point), d = toWorld(direction).normalize();
    const w = o.clone().sub(ray.origin), b = d.dot(ray.direction), k = 1 - b * b;
    return k < 1e-4 ? 0 : (b * w.dot(ray.direction) - w.dot(d)) / k * 1000;
  }

  // 1 画素が、point のあたりで何 mm か
  scaleAt(point) { return this.camera.isOrthographicCamera ? 2 * this.camera.top / this.camera.zoom / this.canvas.clientHeight * 1000 : toWorld(point).distanceTo(this.camera.position) * 2 * Math.tan(THREE.MathUtils.degToRad(this.camera.fov / 2)) / this.canvas.clientHeight * 1000; }

  // ---- 下見 -----------------------------------------------------------------
  empty(group) {
    for (const o of [...group.children]) {
      group.remove(o);
      o.traverse((c) => { if (!c.userData.shared) c.geometry?.dispose(); c.material?.dispose(); });
    }
  }

  mark({ faces = [], edges = [] }) {
    this.empty(this.hints);
    for (const f of faces) {
      const mesh = new THREE.Mesh(f.geometry, new THREE.MeshBasicMaterial({ color: 0x4aa3ff, transparent: true, opacity: 0.45, depthWrite: false, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: -1, polygonOffsetUnits: -1 }));
      mesh.userData.shared = true;
      mesh.applyMatrix4(f.matrix);
      this.hints.add(mesh);
    }
    for (const e of edges) {
      this.hints.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(e.points), new THREE.LineBasicMaterial({ color: 0x5cd0ff, depthTest: false, transparent: true })));
    }
    this.draw();
  }

  // shapes: { line: [点], closed } か { solid: 命令 } か { part: 名前, matrix: 図面の座標の Matrix4 } か { face, by } か { item: 部品の形（show と同じ）, matrix }
  preview(shapes) {
    this.empty(this.ghost);
    const fill = () => new THREE.MeshBasicMaterial({ color: 0x5aa9ff, transparent: true, opacity: 0.3, depthWrite: false, side: THREE.DoubleSide });
    const wire = () => new THREE.LineBasicMaterial({ color: 0x9fd2ff, depthTest: false, transparent: true });
    for (const s of shapes) {
      if (s.line) this.ghost.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints([...s.line, ...(s.closed ? [s.line[0]] : [])].map((p) => V(...p))), wire()));
      if (s.solid) {
        const g = solidGeometry(s.solid);
        if (g) this.ghost.add(new THREE.Mesh(g, fill()), new THREE.LineSegments(new THREE.EdgesGeometry(g, 25), wire()));
      }
      const p = s.part && this.parts.get(s.part), g = s.item && shapeOf(s.item);
      if (p || s.face || g) {
        const box = new THREE.Group();
        box.matrixAutoUpdate = false;
        box.matrix.copy(s.matrix || new THREE.Matrix4().makeTranslation(...s.by)).multiply(UNCAD);
        const at = g ? s.item.matrix : p ? p.mesh.matrix : s.face.matrix;
        if (at) box.matrix.multiply(at);
        const objects = g ? [new THREE.Mesh(g.geometry, fill()), new THREE.LineSegments(g.edges, wire())] : p ? [new THREE.Mesh(p.mesh.geometry, fill()), new THREE.LineSegments(p.lines.geometry, wire())] : [new THREE.Mesh(s.face.geometry, fill())];
        for (const o of objects) o.userData.shared = true;
        box.add(...objects);
        this.ghost.add(box);
      }
    }
    this.ghost.updateMatrixWorld(true);
    this.draw();
  }

  look(name) {
    const dir = { iso: [1, 0.8, 1.2], front: [0, 0, 1], right: [1, 0, 0], top: [0, 1, 0.0001] }[name];
    this.frame(new THREE.Vector3(...dir));
  }

  lookAtCut() {  // 切り口を、真正面から平行投影で見る
    const d = this.plane.normal.clone().negate();
    if (Math.abs(d.y) > 0.9) d.z = 0.0001;  // 真上・真下からは、向きが決まらない
    this.setOrtho(true);
    this.frame(d);
  }

  // 透視投影と平行投影を切り替える。見ている向きと大きさは変えない
  setOrtho(on) {
    const { perspective, ortho } = this.lenses, from = this.camera, { target } = this.controls;
    if (on === (from === ortho)) return;
    const way = from.position.clone().sub(target), tan = Math.tan(THREE.MathUtils.degToRad(perspective.fov / 2));
    this.camera = this.controls.object = on ? ortho : perspective;
    if (on) { ortho.top = way.length() * tan; ortho.zoom = 1; }
    this.camera.position.copy(target).addScaledVector(way.normalize(), on ? this.radius * 50 : ortho.top / ortho.zoom / tan);
    this.limits();
    this.resize();
    this.controls.update();
    this.draw();
  }

  limits() {  // 近づける・離れる限り。平行投影では、距離ではなく倍率で決まる
    const r = this.radius, { ortho } = this.lenses, flat = this.camera === ortho;
    for (const c of Object.values(this.lenses)) { c.near = r / 100; c.far = r * 400; }
    this.controls.minDistance = flat ? 0 : r * 0.1;
    this.controls.maxDistance = flat ? Infinity : r * 60;
    this.controls.minZoom = ortho.top / (r * 20);
    this.controls.maxZoom = ortho.top / (r * 0.01);
  }

  fit() { this.frame(this.camera.position.clone().sub(this.controls.target)); }

  frame(direction) {
    this.resize();  // 横の欄を開いた直後は、幅の変化がまだ届いていない
    const box = this.box || BLANK;
    const center = this.box ? box.getCenter(V()) : V();
    const radius = Math.max(box.getSize(V()).length() / 2, 1e-4);
    const { perspective, ortho } = this.lenses, flat = this.camera === ortho;
    const half = THREE.MathUtils.degToRad(perspective.fov / 2), aspect = this.canvas.clientWidth / this.canvas.clientHeight || 1;
    const narrow = Math.min(half, Math.atan(Math.tan(half) * aspect));
    this.radius = radius;
    ortho.top = radius * 1.08 / Math.min(1, aspect);
    ortho.zoom = 1;
    this.controls.target.copy(center);
    this.camera.position.copy(center).addScaledVector(direction.normalize(), flat ? radius * 50 : radius / Math.sin(narrow) * 1.08);
    this.limits();
    this.resize();
    this.controls.update();
    this.draw();
  }

  resize() {
    const w = this.canvas.clientWidth, h = this.canvas.clientHeight;
    if (!w || !h) return;
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.setSize(w, h, false);
    const { perspective, ortho } = this.lenses;
    perspective.aspect = w / h;
    ortho.bottom = -ortho.top;
    ortho.right = ortho.top * w / h;
    ortho.left = -ortho.right;
    for (const c of Object.values(this.lenses)) c.updateProjectionMatrix();
    this.draw();
  }

  // 動いたときだけ描く（止まっている部品のために GPU を回さない）。
  draw() {
    if (this.queued) return;
    this.queued = true;
    requestAnimationFrame(() => { this.queued = false; this.renderer.render(this.scene, this.camera); this.onDraw?.(); this.onMarks?.(); });
  }
}

// 命令（solid.py と同じ書き方）の下見の形。図面の座標（mm、Z が上）で作る。
function solidGeometry(e) {
  const turn = { x: [0, Math.PI / 2, 0], y: [-Math.PI / 2, 0, 0], z: [0, 0, 0] }[e.axis || 'z'];
  const put = (g) => g.applyMatrix4(new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(...turn))).translate(...e.at);
  const up = (g, h) => g.rotateX(Math.PI / 2).translate(0, 0, h / 2);  // three の円柱は Y に沿う
  const flat = (points, h) => new THREE.ExtrudeGeometry(new THREE.Shape(points.map((p) => new THREE.Vector2(...p))), { depth: Math.abs(h), bevelEnabled: false });
  if (e.op === 'box') return new THREE.BoxGeometry(...e.size).translate(...e.at.map((v, i) => v + e.size[i] / 2));
  if (e.op === 'cylinder') return put(up(new THREE.CylinderGeometry(e.r, e.r, Math.abs(e.h), 48), e.h));
  if (e.op === 'cone') return put(up(e.h > 0 ? new THREE.CylinderGeometry(e.r2, e.r1, e.h, 48) : new THREE.CylinderGeometry(e.r1, e.r2, -e.h, 48), e.h));
  if (e.op === 'sphere') return new THREE.SphereGeometry(e.r, 32, 20).translate(...e.at);
  if (e.op === 'torus') return put(new THREE.TorusGeometry(e.r1, e.r2, 20, 48));
  if (e.op === 'wedge') return flat([[0, 0], [e.size[0], 0], [0, e.size[2]]], e.size[1]).rotateX(Math.PI / 2).translate(e.at[0], e.at[1] + e.size[1], e.at[2]);
  if (e.op === 'extrude') return flat(e.points, e.h).translate(0, 0, e.z + Math.min(0, e.h));
  if (e.op === 'revolve') return new THREE.LatheGeometry([...e.points, e.points[0]].map((p) => new THREE.Vector2(Math.max(0, p[0]), p[1])), 48, 0, Math.abs(e.angle) * Math.PI / 180).rotateX(Math.PI / 2).rotateZ(Math.PI / 2 + Math.min(0, e.angle) * Math.PI / 180).translate(...e.at);
  return null;
}

// 一覧に出す小さな絵（data URL）。items はブロックの中の部品（Viewer.show と同じ書き方）
let studio = null;
export function thumbnail(items) {
  if (!studio) {
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true }), scene = new THREE.Scene(), light = new THREE.DirectionalLight(0xffffff, 2.4);
    renderer.setSize(128, 96);
    light.position.set(2, 4, 3);
    scene.add(new THREE.HemisphereLight(0xdfe8ff, 0x4a4540, 2), light);
    studio = { renderer, scene, camera: new THREE.PerspectiveCamera(30, 4 / 3, 0.001, 1000) };
  }
  const { renderer, scene, camera } = studio, group = new THREE.Group(), box = new THREE.Box3();
  items.forEach((item, i) => {
    const { geometry, pbr, edges } = shapeOf(item), at = item.matrix || new THREE.Matrix4(), material = new THREE.MeshLambertMaterial({ side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 });
    material.color.setRGB(...pbr.baseColorFactor.slice(0, 3));
    if (i) material.color.lerp(new THREE.Color().setHSL(i * 0.382 % 1, 0.6, 0.5), 0.35);
    for (const o of [new THREE.Mesh(geometry, material), new THREE.LineSegments(edges, new THREE.LineBasicMaterial({ color: 0x0d0f13 }))]) { o.applyMatrix4(at); group.add(o); }
    box.union(geometry.boundingBox.clone().applyMatrix4(at));
  });
  const radius = Math.max(box.getSize(V()).length() / 2, 1e-4), center = box.getCenter(V());
  camera.position.copy(center).addScaledVector(V(1, 0.8, 1.2).normalize(), radius / Math.sin(THREE.MathUtils.degToRad(15)) * 0.95);
  camera.near = radius / 100;
  camera.far = radius * 20;
  camera.updateProjectionMatrix();
  camera.lookAt(center);
  scene.add(group);
  renderer.render(scene, camera);
  const url = renderer.domElement.toDataURL();
  scene.remove(group);
  for (const o of group.children) o.material.dispose();
  return url;
}

export const Matrix4 = THREE.Matrix4;
// ブロックの基点 base が at に来るように置く行列（図面の座標）。solid.py の place と同じ
export const placeMatrix = (base, at, axis, angle) => moveMatrix({ op: 'rotate', at, axis, angle }).multiply(moveMatrix({ op: 'move', by: at.map((v, i) => v - base[i]) }));
// 命令の移動・回転・鏡像・拡大を、図面の座標の行列にする。
export function moveMatrix(e, times = 1) {
  const m = new THREE.Matrix4(), at = e.at || [0, 0, 0], axis = { x: V(1, 0, 0), y: V(0, 1, 0), z: V(0, 0, 1) }[e.axis];
  if (e.op === 'move' || e.op === 'copy') return m.makeTranslation(...e.by.map((v) => v * times));
  if (e.op === 'rotate' || e.op === 'polar') m.makeRotationAxis(axis, e.angle * times * Math.PI / 180);
  if (e.op === 'mirror') m.makeScale(...axis.toArray().map((v) => 1 - 2 * v));
  if (e.op === 'scale') m.makeScale(e.by, e.by, e.by);
  return new THREE.Matrix4().makeTranslation(...at).multiply(m).multiply(new THREE.Matrix4().makeTranslation(...at.map((v) => -v)));
}
