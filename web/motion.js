// 動く機械。サーバー（rocky/motion.py）が渡す位置の式を、画面で計算して部品を動かす。図面は変えない。
import { Matrix4, worldMatrix } from './viewer.js';

const CALL = { sqrt: Math.sqrt, sin: Math.sin, cos: Math.cos, tan: Math.tan, asin: Math.asin, acos: Math.acos, atan: Math.atan, abs: Math.abs, radians: (v) => v * Math.PI / 180, degrees: (v) => v * 180 / Math.PI };
const MARK = { '+': (a, b) => a + b, '-': (a, b) => a - b, '*': (a, b) => a * b, '/': (a, b) => a / b, '**': (a, b) => a ** b };

// 式。数、動かす寸法の名前、[計算, 値, …]
export const value = (e, at) => typeof e === 'number' ? e : typeof e === 'string' ? at[e] : e.length > 2 ? MARK[e[0]](value(e[1], at), value(e[2], at)) : CALL[e[0]](value(e[1], at));

function spot(p, at) {  // 置き場所。図面の座標。motion.py の spot と同じ
  const [a, b, c] = p.rot.map((e) => value(e, at) * Math.PI / 180), turn = new Matrix4().makeRotationZ(c).multiply(new Matrix4().makeRotationY(b)).multiply(new Matrix4().makeRotationX(a));
  turn.setPosition(...p.at.map((e) => value(e, at)));
  return p.length === undefined ? turn : turn.multiply(new Matrix4().makeScale(1, 1, value(p.length, at)));  // ばねは、高さ 1 の物を伸ばして置く
}

// 動かす寸法を at にしたときの、今の位置からの動き。部品の名前 → 画面の座標の Matrix4
export function pose(motion, at) {
  const from = Object.fromEntries(motion.drivers.map((d) => [d.name, d.value]));
  return new Map(Object.entries(motion.parts).map(([name, p]) => {
    const way = spot(p, at).multiply(spot(p, from).invert()), before = p.before && new Matrix4().set(...p.before, 0, 0, 0, 1);
    return [name, worldMatrix(before ? before.clone().multiply(way).multiply(before.clone().invert()) : way)];
  }));
}

const KINDS = { hinge: '回転', slide: '直動', screw: 'ねじ' };
const TURN = 6000;  // ミリ秒。端から端まで動かす時間の目安

export function startMotion({ $, el, viewer, doc, change, clashes, say }) {
  let at = {}, playing = '', frame = 0, last = 0, way = 1, checking = false, shown = null;
  const motion = () => doc()?.status !== 'running' && doc()?.motion || null;
  const moved = (m) => m.drivers.some((d) => Math.abs(at[d.name] - d.value) > 1e-9);

  function apply() {
    const m = motion();
    viewer.setPose(m && moved(m) ? pose(m, at) : null);
    if (m) for (const d of m.drivers) {
      const row = $('motionRows').querySelector('[data-driver="' + d.name + '"]');
      if (!row) continue;
      row.querySelector('[type=range]').value = at[d.name];
      const box = row.querySelector('[type=number]');
      if (document.activeElement !== box || playing) box.value = +at[d.name].toFixed(2);
    }
    $('motionKeep').disabled = $('motionBack').disabled = !m || !moved(m);
  }

  function stop() { cancelAnimationFrame(frame); playing = ''; for (const b of $('motionRows').querySelectorAll('button')) b.textContent = '▶'; }

  function play(d) {
    if (playing === d.name) { stop(); return; }
    stop();
    playing = d.name;
    last = performance.now();
    $('motionRows').querySelector('[data-driver="' + d.name + '"] button').textContent = '⏸';
    const step = (now) => {
      if (playing !== d.name) return;
      const span = d.max - d.min, time = d.loop ? TURN * Math.max(0.5, span / 360 / 2) : TURN / 2;  // 何周もする物は、その分だけ長く
      let v = at[d.name] + way * span * Math.min(100, now - last) / time;
      last = now;
      if (d.loop) v = d.min + ((v - d.min) % span + span) % span;
      else if (v >= d.max || v <= d.min) { way = -way; v = Math.min(d.max, Math.max(d.min, v)); }
      at = { ...at, [d.name]: v };
      apply();
      frame = requestAnimationFrame(step);
    };
    if (d.loop) way = 1;
    frame = requestAnimationFrame(step);
  }

  function render() {
    const m = motion(), key = m && JSON.stringify(m.drivers);
    $('motionBar').hidden = !m;
    if (!m) { if (shown) { stop(); viewer.setPose(null); } shown = null; return; }
    if (key === shown) { apply(); return; }
    stop();
    shown = key;
    at = Object.fromEntries(m.drivers.map((d) => [d.name, d.value]));
    $('motionRows').replaceChildren(...m.drivers.map((d) => {
      const move = (v) => { if (!Number.isFinite(v)) return; stop(); at = { ...at, [d.name]: Math.min(d.max, Math.max(d.min, v)) }; apply(); };
      const slide = el('input', { type: 'range', min: d.min, max: d.max, step: (d.max - d.min) / 720, value: d.value, oninput: () => move(slide.valueAsNumber) });
      const box = el('input', { type: 'number', className: 'num', step: 'any', value: +d.value.toFixed(2), onchange: () => move(box.valueAsNumber) });
      slide.setAttribute('aria-label', d.title);
      box.setAttribute('aria-label', d.title + 'の値');
      const row = el('div', { className: 'motionRow' }, el('button', { type: 'button', textContent: '▶', title: d.loop ? '回し続ける' : '行ったり来たりさせる', onclick: () => play(d) }), el('span', { textContent: d.title, title: d.name }), slide, box, el('span', { className: 'unit', textContent: d.unit }));
      row.dataset.driver = d.name;
      return row;
    }));
    const count = Object.keys(m.parts).length, kinds = Object.entries(KINDS).map(([k, t]) => [t, m.joints.filter((j) => j.type === k).length]).filter(([, n]) => n);
    $('motionInfo').textContent = '動く部品 ' + count + ' 個' + (kinds.length ? '・' + kinds.map(([t, n]) => t + ' ' + n).join('・') : '') + (m.springs?.length ? '・ばね ' + m.springs.length : '') + (m.loose.length ? '・⚠ つながりの無い部品: ' + m.loose.join('、') : '');
    $('motionInfo').title = m.joints.slice(0, 30).map((j) => KINDS[j.type] + ': ' + m.groups[j.b][0] + ' ⇔ ' + (j.a < 0 ? '動かない側' : m.groups[j.a][0])).join('\n');
    apply();
  }

  async function check() {  // 動かした途中で、ぶつからないか
    const m = motion(), d = doc();
    if (!m || checking) return;
    checking = true;
    stop();
    $('motionCheck').disabled = true;
    const allowed = (c) => m.allowed.some(([x, y]) => x.includes(c.a) && y.includes(c.b) || x.includes(c.b) && y.includes(c.a));
    const label = $('motionCheck').textContent, pair = (c) => c.a + ' と ' + c.b;
    try {
      const old = new Map((await clashes({})).map((c) => [pair(c), c.volume])), worst = new Map();
      const tries = m.drivers.flatMap((k) => { const n = Math.max(4, Math.ceil(12 / m.drivers.length)); return Array.from({ length: n }, (_, i) => ({ d: k, v: k.min + (k.max - k.min) * i / (k.loop ? n : n - 1) })); });
      for (const [i, t] of tries.entries()) {
        $('motionCheck').textContent = '調べています ' + (i + 1) + '/' + tries.length;
        at = { ...Object.fromEntries(m.drivers.map((k) => [k.name, k.value])), [t.d.name]: t.v };
        apply();
        const found = await clashes({ [t.d.name]: t.v });
        if (doc() !== d) { say('図面が変わったので、やめました', 'rkWarn'); return; }
        for (const c of found) if (!allowed(c) && c.volume > (old.get(pair(c)) || 0) * 1.5 + 1 && c.volume > (worst.get(pair(c))?.volume || 0)) worst.set(pair(c), { ...c, ...t });
      }
      if (!worst.size) say('動かしても、新しい重なりはありません（' + tries.length + ' 姿勢）', 'done');
      for (const [name, c] of [...worst].slice(0, 20)) say('⚠ ' + c.d.title + ' ' + +c.v.toFixed(1) + c.d.unit + ' のとき、' + name + ' が ' + +c.volume.toFixed(1) + ' mm³ 重なります', 'rkWarn');
    } catch (e) { say(e.message, 'rkBad'); } finally {
      checking = false;
      $('motionCheck').disabled = false;
      $('motionCheck').textContent = label;
      back();
    }
  }

  function back() {
    stop();
    const m = motion();
    if (m) at = Object.fromEntries(m.drivers.map((d) => [d.name, d.value]));
    apply();
  }

  $('motionBack').onclick = back;
  $('motionKeep').onclick = async () => {  // 今の姿勢を、図面の位置にする
    stop();
    const now = { ...at }, r = await change((d) => ({ values: { ...d.values, ...now } }));
    say(r.ok ? 'この姿勢を、図面の位置にしました（元に戻すで帰れます）' : r.error, r.ok ? 'done' : 'rkBad');
  };
  $('motionCheck').onclick = check;
  return { render, still: back };
}
