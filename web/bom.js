// 分解表示（部品を離して見せる）と、番号付きの部品表。図面は変えない。

const SIDES = [0, 1, 2].flatMap((axis) => [[axis, 1], [axis, -1]]);

// 部品を離す向きと量。大きい部品から順に置いていき、残りは、もう置いた物に重ならない所まで、一番近い向きへまっすぐ動かす。
// parts は { name, kind（同じ部品の印）, min: [3], max: [3] }。上は Y。{ 名前: [x, y, z] } を返す
export function spread(parts) {
  const low = [0, 1, 2].map((i) => Math.min(...parts.map((p) => p.min[i]))), high = [0, 1, 2].map((i) => Math.max(...parts.map((p) => p.max[i])));
  const middle = low.map((v, i) => (v + high[i]) / 2), whole = Math.max(...high.map((v, i) => v - low[i])), gap = whole * 0.035;
  const bulk = (p) => p.max.reduce((a, v, i) => a * (v - p.min[i]), 1);
  const placed = [], out = {}, before = new Map();
  for (const p of [...parts].sort((a, b) => bulk(b) - bulk(a))) {
    let best = null;
    for (const [axis, sign] of SIDES) {
      const beside = placed.filter((q) => [0, 1, 2].every((i) => i === axis || p.min[i] < q.max[i] + gap && p.max[i] > q.min[i] - gap));
      let go = 0;
      for (let hit = true; hit;) {
        hit = false;
        for (const q of beside) {
          if (p.min[axis] + go * sign < q.max[axis] + gap - 1e-9 && p.max[axis] + go * sign > q.min[axis] - gap + 1e-9) {
            go = sign > 0 ? q.max[axis] + gap - p.min[axis] : p.max[axis] - q.min[axis] + gap;
            hit = true;
          }
        }
      }
      const lean = ((p.min[axis] + p.max[axis]) / 2 - middle[axis]) * sign / (whole / 2);  // もともと端に寄っている向きへ
      const cost = (go + gap * 0.01) * (1 - 0.4 * lean) * (before.get(p.kind) === axis * 2 + (sign > 0) ? 0.6 : 1) * (axis === 1 && sign > 0 ? 0.9 : 1);  // 同じ部品は同じ向きへ。迷ったら上へ
      if (!best || cost < best.cost) best = { cost, go, axis, sign };
    }
    const by = [0, 0, 0];
    by[best.axis] = best.go * best.sign;
    if (!before.has(p.kind)) before.set(p.kind, best.axis * 2 + (best.sign > 0));
    placed.push({ min: p.min.map((v, i) => v + by[i]), max: p.max.map((v, i) => v + by[i]) });
    out[p.name] = by;
  }
  return out;
}

// 同じ部品をまとめた表 [{ number, title, material, parts: [名前], size, mass }]。d は図面（app.js の sheet）
export function table(d) {
  const from = new Map(Object.values(d.groups).flatMap((g) => g.parts.map((n, i) => [n, d.blocks[g.block].parts[i]])));
  const rows = new Map();
  for (const p of d.parts) {
    const title = d.titles[p.name] || d.titles[from.get(p.name)] || '', size = [...p.size].sort((a, b) => b - a);
    const key = [title, p.material, p.volume.toPrecision(4), ...(title ? [] : size.map((v) => v.toFixed(1)))].join('|');  // 組立の部品は、向きが違うと外形も変わる
    if (!rows.has(key)) rows.set(key, { title, material: p.material, parts: [], size: p.size, mass: p.mass });
    rows.get(key).parts.push(p.name);
  }
  return [...rows.values()].map((r, i) => ({ ...r, number: i + 1, title: r.title || from.get(r.parts[0]) || r.parts[0] }));
}

const mass = (kg) => kg >= 1 ? kg.toFixed(3) + ' kg' : (kg * 1000).toPrecision(3) + ' g';
const safe = (v) => '"' + String(v).replace(/^([=+\-@])/, "'$1").replaceAll('"', '""') + '"';  // 表計算で開いたとき、式として動かないように

export function startBom({ $, el, viewer, marks, doc, materials, select, selected }) {
  let open = false, wide = false, rows = [], timer = 0;
  const named = (id) => materials().find((m) => m.id === id)?.title || id;

  viewer.onSpread = (parts) => {
    const kind = new Map(rows.flatMap((r) => r.parts.map((n) => [n, r.number])));
    const by = spread(parts.map((p) => ({ name: p.name, kind: kind.get(p.name) ?? p.name, min: p.rest.min.toArray(), max: p.rest.max.toArray() })));
    return new Map(Object.entries(by).map(([n, v]) => [n, { x: v[0], y: v[1], z: v[2] }]));
  };

  function set(v) {
    viewer.setSpread(v);
    $('spread').value = v;
    $('explode').classList.toggle('on', !$('spreadBar').hidden);
  }

  function to(goal) {  // なめらかに離す・戻す
    cancelAnimationFrame(timer);
    const from = viewer.spread, start = performance.now();
    if (document.hidden) { set(goal); return; }
    const step = (now) => {
      const t = Math.min(1, (now - start) / 600), ease = t * t * (3 - 2 * t);
      set(from + (goal - from) * ease);
      if (t < 1) timer = requestAnimationFrame(step); else if (goal) viewer.fit();
    };
    timer = requestAnimationFrame(step);
  }

  function explode(on = $('spreadBar').hidden) {
    $('spreadBar').hidden = !on;
    to(on ? 1 : 0);
    if (!on) viewer.fit();
  }

  function still() {  // 作図の命令を始める前に、元の位置へ戻す
    cancelAnimationFrame(timer);
    $('spreadBar').hidden = true;
    if (viewer.spread) set(0);
    $('explode').classList.remove('on');
  }

  function show(on = !open) {
    open = on;
    render();
  }

  function render() {
    const d = doc();
    rows = d ? table(d) : [];
    $('explode').disabled = $('bom').disabled = !d || d.parts.length < 1;
    const on = open && rows.length > 0;
    $('bom').classList.toggle('on', on);
    $('bomPanel').hidden = !on;
    if ($('stage').classList.toggle('bom', on) !== wide) { wide = on; viewer.resize(); }
    if (!on) { marks.set('bomMark', []); return; }
    const chosen = selected();
    $('bomCount').textContent = rows.length + ' 種類・' + d.parts.length + ' 個・' + mass(d.parts.reduce((a, p) => a + p.mass, 0));
    $('bomRows').replaceChildren(...rows.map((r) => {
      const pick = () => select(r.parts);
      const row = el('tr', { tabIndex: 0, className: r.parts.every((n) => chosen.has(n)) ? 'sel' : '', title: r.parts.slice(0, 20).join('、') + '\n押すと、この部品を選ぶ', onclick: pick, onkeydown: (e) => { if (e.key === 'Enter') pick(); } },
        ...[r.number, r.title, named(r.material), r.parts.length, r.size.map((v) => +v.toFixed(1)).join(' × '), mass(r.mass)].map((t) => el('td', { textContent: t })));
      return row;
    }));
    marks.set('bomMark', rows.flatMap((r) => r.parts.slice(0, d.parts.length > 40 ? 1 : 4).map((n) => ({ text: r.number, part: n, title: r.title + '（' + r.parts.length + ' 個）', onclick: () => select(r.parts),
      at: viewer.parts.get(n)?.mesh.geometry.boundingBox.getCenter(viewer.controls.target.clone()) })).filter((m) => m.at)));
  }

  function save() {
    const d = doc(), lines = [['番号', '名前', '材質', '数', '幅 X (mm)', '奥行 Y (mm)', '高さ Z (mm)', '1 個の質量 (g)', '合計の質量 (g)', '部品の名前'],
      ...rows.map((r) => [r.number, r.title, named(r.material), r.parts.length, ...r.size.map((v) => +v.toFixed(3)), +(r.mass * 1000).toFixed(3), +(r.mass * 1000 * r.parts.length).toFixed(3), r.parts.join(' ')])];
    const url = URL.createObjectURL(new Blob(['\ufeff' + lines.map((l) => l.map((v) => typeof v === 'number' ? v : safe(v)).join(',')).join('\r\n') + '\r\n'], { type: 'text/csv' }));
    el('a', { href: url, download: (d.file?.name || d.home || '図面') + '_部品表.csv' }).click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  $('explode').onclick = () => explode();
  $('spread').oninput = () => { cancelAnimationFrame(timer); set($('spread').valueAsNumber); };
  $('spreadPlay').onclick = () => to(viewer.spread > 0.5 ? 0 : 1);
  $('bom').onclick = () => show();
  $('bomClose').onclick = () => show(false);
  $('bomSave').onclick = save;
  return { render, explode, show, still };
}
