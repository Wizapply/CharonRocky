// 命令を当てた図面を、サーバーの返事を待たずに画面の中で作る。見た目をすぐ変えるための下書きで、正しい形と計測値は後から届く物に差し替える。
// 決まりは rocky/solid.py の apply_one と同じ。形の計算が要る命令（差、フィレットなど）と、断られそうな命令は null を返し、サーバーに任せる。
import { Matrix4, madeShape, moveMatrix, placeMatrix, span, volumeOf, worldMatrix } from './viewer.js';

export const MAX_PARTS = 256;  // solid.py と同じ
const MAKE = new Set(['box', 'cylinder', 'cone', 'sphere', 'torus', 'wedge', 'extrude', 'revolve']);
const linear = (c) => c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;

function fresh(want, used) {  // solid.py の _fresh
  let name = want.slice(0, 40);
  for (let k = 2; used.has(name); k++) name = want.slice(0, 36) + '_' + k;
  return name;
}

// d: 図面（app.js の sheet）、e: 足す命令、materials: 材質の一覧、file(sha): もう持っている .glb。{ parts, items, blocks, groups } か null
export function guess(d, e, { materials, file }) {
  if (d.parts.length !== d.items.length) return null;
  let all = new Map(d.parts.map((part, i) => [part.name, { part, item: d.items[i] }]));
  let groups = { ...d.groups };
  const blocks = { ...d.blocks }, { op } = e;
  const inside = new Set(Object.values(groups).flatMap((g) => g.parts)), of = e.of === undefined ? [] : [e.of].flat();
  if (of.some((n) => !(n in groups) && (!all.has(n) || inside.has(n)))) return null;
  const fresher = e.name !== undefined ? [e.name] : e.names || [];
  if (op !== 'block' && fresher.some((n) => all.has(n) || n in groups)) return null;
  const inner = of.flatMap((n) => groups[n]?.parts || [n]);
  const look = (id) => { const m = materials.find((x) => x.id === id); return { baseColorFactor: [...m.color.map(linear), 1], metallicFactor: m.metal, roughnessFactor: m.rough }; };
  const density = (id) => materials.find((m) => m.id === id).density * 1e-9;

  const put = (name, item, material, volume) => all.set(name, { item: { ...item, name }, part: { name, material, ...span(item), volume, mass: volume * density(material), solids: 1, valid: true } });
  const moved = ({ part, item }, way, name = part.name) => {  // way: 図面の座標の行列
    const next = { ...item, name, matrix: worldMatrix(way).multiply(item.matrix || new Matrix4()) }, grown = Math.abs(way.determinant());
    return { item: next, part: { ...part, name, ...span(next), volume: part.volume * grown, mass: part.mass * grown } };
  };
  const lay = (name, block, list) => {  // ブロックの配置を 1 つ足す。list は定義と同じ並び
    groups[name] = { block, parts: blocks[block].parts.map((member, i) => {
      const n = fresh(name + '_' + member, new Set([...all.keys(), ...Object.keys(groups), ...fresher]));
      const { part, item } = list[i];
      all.set(n, { part: { ...part, name: n }, item: { ...item, name: n } });
      return n;
    }) };
  };

  if (MAKE.has(op)) {
    const shape = madeShape(e);
    if (!shape) return null;
    put(e.name, { key: 'made:' + JSON.stringify(e), shape, pbr: look(d.material) }, d.material, volumeOf(shape));
  } else if (op === 'move' || op === 'rotate' || op === 'scale' || op === 'mirror' && !e.names) {
    for (const n of inner) all.set(n, moved(all.get(n), moveMatrix(e)));
  } else if (op === 'copy' || op === 'polar' || op === 'mirror') {
    e.names.forEach((name, i) => {
      const source = of[i % of.length], way = moveMatrix(e, Math.floor(i / of.length) + 1), g = groups[source];
      if (g) lay(name, g.block, g.parts.map((n) => moved(all.get(n), way)));
      else all.set(name, moved(all.get(source), way, name));
    });
  } else if (op === 'delete') {
    for (const n of inner) all.delete(n);
    for (const n of of) delete groups[n];
  } else if (op === 'rename') {
    if (e.of in groups) groups = Object.fromEntries(Object.entries(groups).map(([n, g]) => [n === e.of ? e.name : n, g]));
    else all = new Map([...all].map(([n, v]) => n === e.of ? [e.name, { part: { ...v.part, name: e.name }, item: { ...v.item, name: e.name } }] : [n, v]));
  } else if (op === 'material') {
    for (const n of inner) {
      const { part, item } = all.get(n);
      all.set(n, { part: { ...part, material: e.material, mass: part.volume * density(e.material) }, item: { ...item, key: item.key + e.material, pbr: look(e.material) } });
    }
  } else if (op === 'block') {
    if (e.name in blocks) return null;
    blocks[e.name] = { at: e.at, parts: inner, shapes: inner.map((n) => ({ material: all.get(n).part.material, item: all.get(n).item })) };
    for (const n of of) delete groups[n];
    groups[fresh(e.name.slice(0, 37) + '_1', new Set([...all.keys(), ...Object.keys(groups)]))] = { block: e.name, parts: inner };
  } else if (op === 'place') {
    const block = blocks[e.block], way = block && placeMatrix(block.at, e.at, e.axis, e.angle);
    const list = block?.shapes?.map((s) => ({ material: s.material, item: s.item || file(s.sha) && { key: s.sha, buffer: file(s.sha), matrix: s.matrix && new Matrix4().set(...s.matrix) } }));
    if (!list || list.some((s) => !s.item)) return null;
    lay(e.name, e.block, list.map(({ material, item }) => {
      const next = { ...item, matrix: worldMatrix(way).multiply(item.matrix || new Matrix4()) }, volume = volumeOf(next);
      return { item: next, part: { material, ...span(next), volume, mass: volume * density(material), solids: 1, valid: true } };
    }));
  } else if (op === 'explode') {
    if (of.some((n) => !(n in groups))) return null;
    for (const n of of) delete groups[n];
  } else return null;
  if (all.size > MAX_PARTS) return null;
  return { parts: [...all.values()].map((v) => v.part), items: [...all.values()].map((v) => v.item), blocks, groups };
}
