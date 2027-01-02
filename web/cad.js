// 手で作図する所。AutoCAD のソリッドと同じ流れで、リボンかコマンド行から命令を選び、点や数を順に答える。
// 正しい形を作るのはサーバー（rocky/solid.py）。ここは命令（JSON）を組み立て、下見を見せるだけ。
import { MAX_PARTS } from './guess.js';
import { moveMatrix, placeMatrix } from './viewer.js';

const AXES = { X: 'x', Y: 'y', Z: 'z' };
const TITLES = { box: '直方体', cylinder: '円柱', cone: '円錐', sphere: '球', torus: '輪', wedge: 'くさび', extrude: '押し出し', revolve: '回転体', insert: '標準部品',
  move: '移動', copy: '複写', rotate: '回転', mirror: '鏡像', polar: '円形配列', scale: '尺度変更', union: '和', subtract: '差', intersect: '交差',
  fillet: 'フィレット', chamfer: '面取り', press: '押し引き', shell: 'シェル', delete: '削除', rename: '名前の変更', material: '材質',
  import: 'STEP の取り込み', block: 'ブロック化', place: 'ブロックの配置', explode: '分解' };
const FIELDS = { at: '位置', size: '大きさ', r: '半径', r1: '半径 1', r2: '半径 2', h: '高さ', z: '底の高さ', angle: '角度', d: '量', t: '肉厚', by: '移動量' };
// [命令, 絵, 名前, 説明, 別名…]。null は区切り
const RIBBON = [
  ['作成', [['BOX', '⬛', '直方体', '2 つの角と高さ', 'REC'], ['CYLINDER', '🛢', '円柱', '中心、半径、高さ', 'CYL'], ['CONE', '🔺', '円錐', '中心、底と上の半径、高さ'],
    ['SPHERE', '⚪', '球', '中心と半径', 'SPH'], ['TORUS', '🍩', '輪', '中心、輪の半径、管の半径', 'TOR'], ['WEDGE', '📐', 'くさび', '2 つの角と高さ', 'WE'],
    ['EXTRUDE', '⬆', '押し出し', '線で囲んで、高さを付ける', 'EXT', 'PL', 'PLINE', 'L'], ['REVOLVE', '🔄', '回転体', '正面に半分の断面を描き、Z 軸のまわりに回す', 'REV'],
    ['IMPORT', '📂', '取り込み', 'STEP（.step / .stp）の部品を、図面に入れる。3D に落としてもよい', 'IMP', 'STEPIN']]],
  ['修正', [['MOVE', '✥', '移動', '選んで、基点から先へ動かす', 'M'], ['COPY', '⧉', '複写', '選んで、置く所を続けて指す', 'CO', 'CP'], ['ROTATE', '↻', '回転', '基点のまわりに回す', 'RO'],
    ['MIRROR', '◨', '鏡像', '平面の反対側へ写す', 'MI'], ['ARRAY', '⁘', '配列', '円形か直線に並べる', 'AR'], ['SCALE', '⤢', '尺度', '倍率で大きさを変える', 'SC'], ['ERASE', '🗑', '削除', '選んだ部品を消す', 'E', 'DEL']]],
  ['ソリッド編集', [['UNION', '∪', '和', '選んだ部品を 1 つにする', 'UNI'], ['SUBTRACT', '∖', '差', '部品から、別の部品の形をくり抜く', 'SU'], ['INTERSECT', '∩', '交差', '重なった所だけを残す', 'IN'],
    ['FILLET', '◜', 'フィレット', '辺を丸める', 'F', 'FILLETEDGE'], ['CHAMFER', '◿', '面取り', '辺を斜めに落とす', 'CHA', 'CHAMFEREDGE'],
    ['PRESSPULL', '⇕', '押し引き', '平らな面を動かして、厚くしたり削ったりする', 'PP', 'PRESS'], ['SHELL', '▣', 'シェル', '選んだ面を開け、中をくり抜いて箱にする', 'SH']]],
  ['ブロック', [['BLOCK', '🧩', 'ブロック化', '選んだ部品をまとめて、名前を付ける。同じ物をいくつでも置けるようになる', 'B'], ['INSERT', '📍', '挿入', 'ブロックを、点を指して置く。続けて置ける', 'I'],
    ['EXPLODE', '💥', '分解', 'ブロックを、ばらの部品に戻す', 'X'], ['PART', '🔩', '標準部品', 'ボルト・軸受・歯車などを、下の一覧から選んで置く']]],
  ['AI', [['ASK', '📌', 'ここを頼む', '直してほしい面・辺・部品を指して、AI に言葉で頼む', 'AI']]],
  ['確認', [['DIST', '📏', '距離', '2 点の距離を測る', 'DI'], ['INTERFERE', '⚠', '干渉', '部品どうしが重なっていないか調べる', 'INF'], ['HIDE', '👁', '隠す', '選んだ部品を隠す。何も選んでいなければ全部出す', 'H']]],
];
const OTHER = [['UNDO', 'U'], ['REDO'], ['ZOOM', 'Z', 'FIT'], ['TOP'], ['FRONT'], ['RIGHT'], ['ISO'], ['PERSPECTIVE', 'PERS'], ['XRAY', 'XR'], ['SECTION', 'SEC', 'SECTIONPLANE'], ['EXPLODEVIEW', 'EV'], ['BOM', 'PARTSLIST'], ['NEW'], ['SAVE', 'QSAVE'], ['HELP', '?']];
const CALM = new Set([...OTHER.map(([n]) => n), 'ASK', 'HIDE', 'INTERFERE', 'ERASE']);  // 部品を離したり動かしたりした見た目のままで使える命令
const COMMANDS = new Map([...RIBBON.flatMap(([, list]) => list.map(([id, , , , ...more]) => [id, ...more])), ...OTHER].flatMap((names) => names.map((n) => [n, names[0]])));

const NAME = /^[\p{L}_][\p{L}\p{N}_-]{0,39}$/u;

class Cancel extends Error {}
const round = (v, step = 0.001) => +(Math.round(v / step) * step).toFixed(4) || 0;
const text = (v) => String(+(+v).toFixed(3));
const add = (a, b) => a.map((v, i) => v + b[i]);
const sub = (a, b) => a.map((v, i) => v - b[i]);
const size = (v) => Math.hypot(...v);

// doc(): 今の図面 / change(make, 説明): 図面を変える。{ ok, error } を返す / act: 図面の外の操作（undo など）
export function startCad({ $, el, viewer, doc, change, act, materials, clashes }) {
  const selected = new Set();
  let wait = null;       // 今、答えを待っていること
  let command = '';      // 動いている命令
  let repeat = '';       // 右クリックや Enter でくり返す命令
  let mouse = null;      // canvas の中の位置
  let hover = '';
  let busy = false;
  let ready = false;     // 最初の図面ができた
  const later = [];      // 計算の間（と、最初の図面ができる前）に打たれた Enter。後で順に入れる
  let last = { r: 2, d: 2, t: 2 };
  let base = null;       // 直前に指した点（相対座標の元）
  const mode = { snap: true, ortho: false, osnap: true };
  const open = new Set();  // 履歴で開いている行
  const wide = new Set();  // 部品の一覧で、中を開いているブロック

  const on = () => !!doc() && doc().status !== 'running';
  const parts = () => doc()?.parts || [];
  const groups = () => doc()?.groups || {};
  const unit = (name) => Object.keys(groups()).find((g) => groups()[g].parts.includes(name)) || name;  // ブロックの中の部品なら、その配置の名前
  const inner = (name) => groups()[name]?.parts || [name];
  const solids = (of) => of.flatMap(inner);  // 下見に使う、部品の名前
  const units = () => [...new Set(parts().map((p) => unit(p.name)))];
  const picked = () => units().filter((u) => selected.has(inner(u)[0]));
  const say = (t, cls) => {
    const log = $('cadLog');
    log.append(el('div', { textContent: t, className: cls || '' }));
    while (log.children.length > 60) log.firstChild.remove();
    log.scrollTop = log.scrollHeight;
  };

  // ---- 答えを待つ -------------------------------------------------------------
  function ask(kind, prompt, more = {}) {
    return new Promise((resolve, reject) => {
      wait = { kind, prompt, resolve, reject, ...more };
      showPrompt();
      move();
    });
  }

  function answer(value) {
    const w = wait;
    wait = null;
    $('cadTip').hidden = true;
    w.resolve(value);
  }

  function cancel() {
    later.length = 0;
    if (wait) { const w = wait; wait = null; w.reject(new Cancel()); } else if (!command) select([]);
    $('cadInput').value = '';
  }

  function showPrompt() {
    const w = wait;
    $('cadPrompt').textContent = busy ? '計算しています…' : w ? command + '  ' + w.prompt + (w.def !== undefined ? ' <' + (typeof w.def === 'number' ? text(w.def) : w.def) + '>' : '') + ':' : 'コマンド:';
    $('cadKeys').replaceChildren(...Object.entries(w?.keys || {}).map(([k, t]) => el('button', { type: 'button', textContent: t + '(' + k + ')', onclick: () => { enter(k); $('cadInput').focus(); } })),
      ...(w?.picks || []).map((t) => el('button', { type: 'button', textContent: t, onclick: () => { enter(t); $('cadInput').focus(); } })));
    $('cadInput').placeholder = w ? w.kind !== 'point' ? '' : w.from ? '30,20（前の点からの差。#30,20 なら図面の座標）' : 'クリックするか、10,20' : on() ? '命令（BOX、CYL、SU、F …）か、上のボタン' : '';
    $('stage').classList.toggle('drawing', on());
    $('stage').classList.toggle('asking', !!w && w.kind !== 'parts');
    for (const b of $('cadRibbon').querySelectorAll('[data-cmd]')) { b.classList.toggle('on', b.dataset.cmd === command); b.disabled = !on() || busy; }
    $('cadUndo').disabled = !on() || !doc().undo.length;
    $('cadRedo').disabled = !on() || !doc().redo.length;
  }

  const point = async (prompt, more = {}) => {
    const p = await ask('point', prompt, { from: base, plane: 'z', level: 0, ...more });
    if (Array.isArray(p)) base = p;
    return p;
  };
  const number = (prompt, more) => ask('number', prompt, { min: 0.001, ...more });
  const choose = (prompt, keys, def) => ask('key', prompt, { keys, def });

  async function need(prompt, min = 1, fresh) {  // 部品を選ばせる。命令の前に選んであれば、それを使う
    if (fresh) select([]);
    if (picked().length < min || fresh) {
      await ask('parts', prompt + '（' + (min > 1 ? min + ' つ以上、' : '') + 'クリックして Enter）', { min });
    }
    return picked();
  }

  async function edges(prompt) {
    const found = [];
    const part = selected.size === 1 ? [...selected][0] : '';
    select([]);
    await ask('edge', prompt + '（クリックして Enter）', { found, only: part && parts().length > 1 ? part : '' });
    return found;
  }

  const taken = () => new Set([...parts().map((p) => p.name), ...Object.keys(groups()), ...doc().edits.flatMap((e) => [e.name, ...(e.names || [])])]);
  function fresh(root, count = 1) {  // まだ使っていない名前
    const used = taken(), names = [];
    for (let n = 1; names.length < count; n++) if (!used.has(root + n)) names.push(root + n);
    return names;
  }
  const copies = (of, times) => {
    const names = [], used = taken();
    for (let i = 0; i < times; i++) {
      for (const n of of) {
        const root = (groups()[n]?.block || n.replace(/_?\d+$/, '')).slice(0, 30);
        let k = 2;
        while (used.has(root + '_' + k)) k++;
        used.add(root + '_' + k);
        names.push(root + '_' + k);
      }
    }
    return names;
  };

  const box = (name) => { const p = parts().find((q) => q.name === name); return p?.min ? { in: [...p.min, ...p.size].map((v) => round(v)) } : {}; };  // 後で大きさが変わっても、選んだ辺や面を追えるように

  async function commit(edit) {
    busy = true;
    const slow = setTimeout(showPrompt, 300);  // すぐ終わるなら、表示を変えない
    const made = await change((d) => ({ edits: [...d.edits, edit] }), true);
    clearTimeout(slow);
    busy = false;
    viewer.preview([]);
    viewer.mark({});
    setTimeout(catchUp);
    if (!made.ok) { say(made.error, 'rkBad'); return false; }
    say(describe(edit), 'done');
    return true;
  }

  function catchUp() {  // 計算の間に打った分を、順に入れる
    if (busy || !ready || !later.length) return;
    enter(later.shift());
    setTimeout(catchUp);
  }

  // ---- 命令 ------------------------------------------------------------------
  const rect = (a, b) => [[a[0], a[1], a[2]], [b[0], a[1], a[2]], [b[0], b[1], a[2]], [a[0], b[1], a[2]]];
  const boxOf = (a, b, h) => ({ at: [Math.min(a[0], b[0]), Math.min(a[1], b[1]), a[2] + Math.min(0, h)].map((v) => round(v)), size: [Math.abs(b[0] - a[0]), Math.abs(b[1] - a[1]), Math.abs(h)].map((v) => round(v)) });
  const circle = (c, r) => Array.from({ length: 48 }, (_, i) => [c[0] + r * Math.cos(i * Math.PI / 24), c[1] + r * Math.sin(i * Math.PI / 24), c[2]]);
  const tall = (at, make, prompt = '高さを指定') => number(prompt, { along: [at, [0, 0, 1]], min: undefined, zero: true, preview: (h) => [{ solid: make(h) }] });
  const radius = (c, prompt, more) => number(prompt, { around: c, preview: (r) => [{ line: circle(c, r), closed: true }], tip: '半径 ', ...more });

  async function block(op) {
    const a = await point('最初の角を指定');
    const b = await point('反対の角を指定（40,30 のように幅と奥行でもよい）', { level: a[2], sized: true, preview: (p) => [{ line: rect(a, p), closed: true }], tip: (p) => text(Math.abs(p[0] - a[0])) + ' × ' + text(Math.abs(p[1] - a[1])) });
    if (Math.abs(b[0] - a[0]) < 0.01 || Math.abs(b[1] - a[1]) < 0.01) throw new Error('幅か奥行が 0 です');
    const typed = b[2] - a[2];  // 40,30,20 と打てば、高さまで決まる
    const h = Math.abs(typed) > 0.01 ? typed : await tall([(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, a[2]], (v) => ({ op, ...boxOf(a, b, v) }));
    await commit({ op, name: fresh(op)[0], ...boxOf(a, b, h) });
  }

  async function outline(plane) {  // 線で囲む。[[x, y], …] と、描いた高さ
    const points = [await point('最初の点を指定', { plane, flat: plane === 'y' })];
    const keys = () => ({ ...(points.length > 2 ? { C: '閉じる' } : {}), ...(points.length > 1 ? { U: '1 つ戻す' } : {}) });
    while (true) {
      const p = await point('次の点を指定' + (points.length > 2 ? '（Enter で閉じる）' : ''), { from: points.at(-1), plane, flat: plane === 'y', level: plane === 'z' ? points[0][2] : points[0][1], empty: points.length > 2, keys: keys(), first: points.length > 2 ? points[0] : null,
        preview: (q) => [{ line: [...points, q], closed: points.length > 1 }], tip: (q) => text(size(sub(q, points.at(-1)))) + ' mm' });
      if (p === 'U') { points.pop(); base = points.at(-1); continue; }
      if (p === null || p === 'C' || points.length > 2 && size(sub(p, points[0])) < 0.01) break;
      if (size(sub(p, points.at(-1))) > 0.01) points.push(p);
    }
    viewer.preview([{ line: points, closed: true }]);  // 最後のマウスの位置まで延びた線を残さない
    return points;
  }

  async function shift(of, done) {  // 基点と先を聞いて、動かす量を返す
    const a = await point('基点を指定', { from: null, any: true });
    return [a, (p) => solids(of).map((n) => ({ part: n, matrix: moveMatrix({ op: 'move', by: sub(p, a) }) })), (p) => sub(p, a).map((v) => round(v))];
  }

  const RUN = {
    BOX: () => block('box'),
    WEDGE: () => block('wedge'),
    async CYLINDER() {
      const at = await point('底の中心を指定');
      const r = await radius(at, '底の半径を指定（d40 なら直径）');
      const h = await tall(at, (v) => ({ op: 'cylinder', at, r, h: v }));
      await commit({ op: 'cylinder', name: fresh('cyl')[0], at, r, h, axis: 'z' });
    },
    async CONE() {
      const at = await point('底の中心を指定');
      const r1 = await radius(at, '底の半径を指定（d40 なら直径）');
      const r2 = await number('上の半径を指定（0 で尖る）', { min: 0, def: 0, around: [at[0], at[1], at[2]], idle: true });
      const h = await tall(at, (v) => ({ op: 'cone', at, r1, r2, h: v }));
      await commit({ op: 'cone', name: fresh('cone')[0], at, r1, r2, h, axis: 'z' });
    },
    async SPHERE() {
      const at = await point('中心を指定');
      const r = await radius(at, '半径を指定（d40 なら直径）', { preview: (v) => [{ solid: { op: 'sphere', at, r: v } }] });
      await commit({ op: 'sphere', name: fresh('sphere')[0], at, r });
    },
    async TORUS() {
      const at = await point('中心を指定');
      const r1 = await radius(at, '輪の半径を指定（管の中心まで）');
      const r2 = await number('管の半径を指定', { around: at, minus: r1, preview: (v) => v < r1 ? [{ solid: { op: 'torus', at, r1, r2: v } }] : [], tip: '管の半径 ' });
      await commit({ op: 'torus', name: fresh('torus')[0], at, r1, r2, axis: 'z' });
    },
    async EXTRUDE() {
      const drawn = await outline('z'), points = drawn.map((p) => [round(p[0]), round(p[1])]), z = round(drawn[0][2]);
      const h = await tall(drawn.at(-1), (v) => ({ op: 'extrude', points, z, h: v }), '押し出す高さを指定');
      await commit({ op: 'extrude', name: fresh('solid')[0], points, z, h });
    },
    async REVOLVE() {
      act.look('front');
      say('正面（X は右、Z は上）に、回す断面の半分を描いてください。Z 軸（X = 0）のまわりに回します');
      const points = (await outline('y')).map((p) => [round(p[0]), round(p[2])]);
      const angle = await number('回す角度を指定', { min: -360, max: 360, zero: true, def: 360, idle: true });
      if (await commit({ op: 'revolve', name: fresh('solid')[0], points, at: [0, 0, 0], angle })) act.look('iso');
    },
    async MOVE() {
      const of = await need('動かす部品を選択'), [from, preview, by] = await shift(of);
      const to = await point('動かす先を指定', { from, level: from[2], preview, tip: (p) => by(p).map(text).join(', ') });
      await commit({ op: 'move', of, by: by(to) });
    },
    async COPY() {
      const of = await need('写す部品を選択'), [from, preview, by] = await shift(of);
      for (let first = true; ; first = false) {
        const to = await point('置く所を指定' + (first ? '' : '（Enter で終わる）'), { from, level: from[2], preview, empty: !first, tip: (p) => by(p).map(text).join(', ') });
        if (to === null || !await commit({ op: 'copy', of, names: copies(of, 1), by: by(to) })) return;
      }
    },
    async ROTATE() {
      const of = await need('回す部品を選択');
      const at = await point('基点を指定', { from: null, any: true });
      const axis = AXES[await choose('回す軸', { X: 'X 軸', Y: 'Y 軸', Z: 'Z 軸' }, 'Z')];
      const angle = await number('角度を指定', { min: -360, max: 360, zero: true, spin: axis === 'z' ? at : null, def: 90, preview: (v) => solids(of).map((n) => ({ part: n, matrix: moveMatrix({ op: 'rotate', at, axis, angle: v }) })), tip: '角度 ' });
      await commit({ op: 'rotate', of, at, axis, angle });
    },
    async MIRROR() {
      const of = await need('写す部品を選択');
      const axis = AXES[await choose('どの向きに写すか', { X: '左右（X）', Y: '前後（Y）', Z: '上下（Z）' }, 'X')];
      const at = await point('鏡の面が通る点を指定', { from: null, any: true, preview: (p) => solids(of).map((n) => ({ part: n, matrix: moveMatrix({ op: 'mirror', at: p, axis }) })) });
      const drop = await choose('元の部品を消しますか', { Y: '消す', N: '残す' }, 'N') === 'Y';
      await commit({ op: 'mirror', of, names: drop ? null : copies(of, 1), at, axis });
    },
    async ARRAY() {
      const of = await need('並べる部品を選択');
      const polar = await choose('並べ方', { P: '円形', L: '直線' }, 'P') === 'P';
      const at = polar ? await point('回す中心を指定', { from: null, any: true }) : null;
      const count = await number('全部の個数（元を含む）', { min: 2, max: Math.max(2, Math.floor((MAX_PARTS - parts().length) / solids(of).length) + 1), whole: true, def: polar ? 6 : 4, idle: true });
      if (polar) {
        const total = await number('全体の角度', { min: -360, max: 360, zero: true, def: 360, idle: true });
        const angle = +(Math.abs(total) === 360 ? total / count : total / (count - 1)).toFixed(6);
        await commit({ op: 'polar', of, names: copies(of, count - 1), at, axis: 'z', angle });
      } else {
        const [from, , by] = await shift(of);
        const to = await point('隣までの間隔を指定', { from, level: from[2], tip: (p) => by(p).map(text).join(', '),
          preview: (p) => Array.from({ length: count - 1 }, (_, i) => solids(of).map((n) => ({ part: n, matrix: moveMatrix({ op: 'copy', by: by(p) }, i + 1) }))).flat() });
        await commit({ op: 'copy', of, names: copies(of, count - 1), by: by(to) });
      }
    },
    async SCALE() {
      const of = await need('大きさを変える部品を選択');
      const at = await point('基点を指定（ここは動かない）', { from: null, any: true });
      const by = await number('倍率を指定', { min: 0.01, max: 100, def: 2, idle: true });
      await commit({ op: 'scale', of, at, by });
    },
    async ERASE() { await commit({ op: 'delete', of: await need('消す部品を選択') }); },
    async UNION() { await commit({ op: 'union', of: await need('1 つにする部品を選択', 2) }); },
    async INTERSECT() { await commit({ op: 'intersect', of: await need('重なりを残す部品を選択', 2) }); },
    async SUBTRACT() {
      const of = await need('くり抜かれる部品を選択');
      say('くり抜かれる側: ' + of.join('、'));
      const by = (await need('くり抜く形（引く部品）を選択', 1, true)).filter((n) => !of.includes(n));
      if (!by.length) throw new Error('くり抜く側に、別の部品を選んでください');
      await commit({ op: 'subtract', of, by, keep: false });
    },
    async FILLET() {
      const found = await edges('丸める辺を選択');
      const r = await number('半径を指定', { def: last.r, idle: true });
      last.r = r;
      await commit({ op: 'fillet', of: found[0].part, edges: found.map((e) => e.point.map((v) => round(v))), r, ...box(found[0].part) });
    },
    async CHAMFER() {
      const found = await edges('面取りする辺を選択');
      const d = await number('落とす幅を指定', { def: last.d, idle: true });
      last.d = d;
      await commit({ op: 'chamfer', of: found[0].part, edges: found.map((e) => e.point.map((v) => round(v))), d, ...box(found[0].part) });
    },
    async PRESSPULL() {
      const f = await ask('face', '動かす平らな面をクリック');
      const keep = () => viewer.mark({ faces: [f] });
      keep();
      const d = await number('動かす量を指定（マイナスで削る）', { min: undefined, zero: true, along: [f.point, f.normal], tip: '', preview: (v) => [{ face: f, by: f.normal.map((n) => n * v) }] });
      await commit({ op: 'press', of: f.part, face: f.point.map((v) => round(v)), d, ...box(f.part) });
    },
    async SHELL() {
      const found = [];
      await ask('face', '開ける面をクリックして Enter', { found });
      const t = await number('肉厚を指定', { def: last.t, idle: true });
      last.t = t;
      await commit({ op: 'shell', of: found[0].part, faces: found.map((f) => f.point.map((v) => round(v))), t, ...box(found[0].part) });
    },
    async BLOCK() {
      const of = await need('ブロックにする部品を選択'), blocks = doc().blocks;
      let n = 1;
      while ('block' + n in blocks) n++;
      const name = await ask('text', 'ブロックの名前を入力', { def: 'block' + n, check: (t) => !NAME.test(t) ? '名前は、文字で始まる 40 字までの英数字・日本語・_・- にしてください' : t in blocks ? 'ブロック ' + t + ' は、もうあります' : '' });
      const list = solids(of).map((k) => parts().find((p) => p.name === k));
      const low = [0, 1, 2].map((i) => Math.min(...list.map((p) => p.min[i]))), high = [0, 1, 2].map((i) => Math.max(...list.map((p) => p.min[i] + p.size[i])));
      const at = await point('基点を指定（置くときに、指した点に来る所。Enter で底の中央）', { from: null, any: true, empty: true });
      if (await commit({ op: 'block', name, of, at: (at || [(low[0] + high[0]) / 2, (low[1] + high[1]) / 2, low[2]]).map((v) => round(v)) })) {
        act.palette('blocks');
        say('下の「ブロック」の ' + name + ' を押すか、INSERT で、同じ物をいくつでも置けます');
      }
    },
    async INSERT(name) {  // ブロックを続けて置く
      const names = Object.keys(doc().blocks);
      if (!names.length) throw new Error('この図面には、まだブロックがありません。部品を選んで BLOCK でまとめてください');
      name ??= names.length === 1 ? names[0] : await ask('text', '置くブロックの名前', { picks: names, def: names.at(-1), check: (t) => t in doc().blocks ? '' : 'ブロック ' + t + ' はありません' });
      const block = doc().blocks[name], items = await act.block(name);
      let angle = 0;
      for (let first = true; ;) {
        const at = await point(name + ' を置く点を指定' + (first ? '' : '（Enter で終わる）'), { from: null, any: true, empty: !first, keys: { R: '回す' },
          preview: (p) => items.map((item) => ({ item, matrix: placeMatrix(block.at, p, 'z', angle) })), tip: (p) => p.map(text).join(', ') });
        if (at === null) return;
        if (at === 'R') { angle = await number('向きを指定（度）', { min: -360, max: 360, def: (angle + 90) % 360, idle: true }); continue; }
        if (!await commit({ op: 'place', name: copies([name], 1)[0], block: name, at: at.map((v) => round(v)), axis: 'z', angle })) return;
        first = false;
      }
    },
    async EXPLODE() {
      const of = (await need('ばらに戻すブロックを選択')).filter((n) => n in groups());
      if (!of.length) throw new Error('選んだ物は、ブロックではありません');
      await commit({ op: 'explode', of });
    },
    async PART(part) {  // 標準部品を図面に置く
      if (!part) { act.palette('standard'); say('下の一覧から、置く部品を押してください'); return; }
      const at = await point(part.title + 'を置く点を指定', { empty: true });
      await commit({ op: 'insert', name: fresh(part.id)[0], at: at || [0, 0, 0], spec: { part: part.id, material: part.material, params: Object.fromEntries(part.params.map((p) => [p.key, p.default])) } });
    },
    async IMPORT(file) {  // STEP を読んで、書いてある位置に置く
      if (!file) { act.openStep(); return; }
      if (file.size > 44e6) throw new Error('「' + file.name + '」は大きすぎます（44 MB まで）');
      busy = true;
      showPrompt();
      say('「' + file.name + '」を読んでいます…');
      let got;
      try { got = await act.importStep(file); } finally { busy = false; }
      const used = taken(), names = got.names.map((n) => {  // 今ある名前とぶつかる物は、番号を付ける
        let name = n;
        for (let k = 2; used.has(name); k++) name = n.slice(0, 36) + '_' + k;
        used.add(name);
        return name;
      });
      const first = !parts().length;
      if (!await commit({ op: 'import', names, files: got.files, ways: got.ways })) return;
      if (first) viewer.fit();
      if (got.broken) say('⚠ 壊れている形が ' + got.broken + ' 個あります。直すまで保存できません', 'rkWarn');
      say('材質は入っていないので、' + (materials().find((m) => m.id === doc().material)?.title || '鋼') + 'にしました。選んで、インスペクターで変えられます');
      say('形そのものは AI へ送りません（部品の名前と、大きさなどの計測値は送ります）。メーカーの CAD は、提供元の利用条件を確かめてください');
    },
    async ASK() {
      act.askAi();
      for (const n of selected) { const p = viewer.parts.get(n); if (p && selected.size <= 6) act.pin(viewer.spotOf(p)); }
      select([]);
      for (let whole = false; ;) {
        const s = await ask('spot', '直してほしい' + (whole ? '部品' : '面か辺') + 'をクリック（Enter で終わり、右の欄に書く）', { empty: true, whole, keys: { P: whole ? '面や辺を指す' : '部品ごと指す' } });
        if (s === null) break;
        if (s === 'P') { whole = !whole; continue; }
        act.pin(s);
      }
      act.askAi(true);
    },
    async DIST() {
      const a = await point('1 つ目の点を指定', { from: null, any: true });
      const b = await point('2 つ目の点を指定', { from: a, level: a[2], any: true, preview: (p) => [{ line: [a, p] }], tip: (p) => text(size(sub(p, a))) + ' mm' });
      const d = sub(b, a);
      say('距離 ' + text(size(d)) + ' mm（X ' + text(d[0]) + '、Y ' + text(d[1]) + '、Z ' + text(d[2]) + '）', 'done');
    },
    async INTERFERE() {
      if (parts().length < 2) throw new Error('部品が 2 つ以上あるときに使えます');
      busy = true;
      showPrompt();
      say('部品どうしの重なりを調べています…');
      let found;
      try { found = await clashes(); } finally { busy = false; }
      if (!found.length) { say('重なりはありません', 'done'); return; }
      for (const c of found.slice(0, 20)) say('⚠ ' + c.a + ' と ' + c.b + ' が ' + text(c.volume) + ' mm³ 重なっています', 'rkWarn');
      select(found.flatMap((c) => [c.a, c.b]));
    },
    async HIDE() {
      const list = [...viewer.parts.values()], of = list.filter((p) => selected.has(p.name));
      for (const p of of.length ? of : list) p.state = of.length ? 2 : 0;
      select([]);
      viewer.apply();
      render();
    },
    async UNDO() { act.undo(); },
    async REDO() { act.redo(); },
    async ZOOM() { viewer.fit(); },
    async TOP() { act.look('top'); }, async FRONT() { act.look('front'); }, async RIGHT() { act.look('right'); }, async ISO() { act.look('iso'); },
    async PERSPECTIVE() { act.view.lens(); },
    async SECTION() { act.view.section(); },
    async EXPLODEVIEW() { act.view.explode(); },
    async BOM() { act.view.bom(); },
    async XRAY() {  // 選んであれば、その部品だけを半透明にする
      const of = [...viewer.parts.values()].filter((p) => selected.has(p.name));
      if (!of.length) { act.view.xray(); return; }
      const to = of.every((p) => p.state === 1) ? 0 : 1;
      for (const p of of) p.state = to;
      viewer.apply();
      render();
    },
    async NEW() { act.fresh(); },
    async SAVE() { act.save(); },
    async HELP() {
      for (const [, list] of RIBBON) for (const [id, , title, note, short] of list) say((short && short.length < id.length ? short + ' / ' : '') + id + '  ' + title + ': ' + note);
      say('PERS  透視と平行の切り替え、XR  半透明（選んであれば、その部品だけ）、SEC  断面（3D の上で Shift+ホイールで動かす）');
      say('点: 10,20 か 10,20,5。2 点目からは前の点からの差（#10,20 なら図面の座標、50<30 なら距離と角度）。数だけなら、マウスの向きへその距離');
      say('右クリック・Enter・スペース: 決定か、前の命令のくり返し。Esc: やめる。F3 吸い付き、F8 直交、F9 目盛り');
    },
  };

  async function run(id, given) {  // given: 下の一覧で選んだ、置く物
    if (!on() || busy) return;
    if (command) { cancel(); await new Promise((done) => setTimeout(done)); }
    if (!CALM.has(id)) act.view.still();  // 図面の座標で描くので、元の位置へ戻す
    command = id;
    if (!OTHER.some(([n]) => n === id)) repeat = id;
    base = null;
    try { await RUN[id](given); } catch (e) {
      if (e instanceof Cancel) say('*キャンセル*'); else { say(e.message, 'rkBad'); if (!(e instanceof Error)) console.error(e); }
    }
    command = '';
    wait = null;
    busy = false;
    setTimeout(catchUp);
    viewer.preview([]);
    viewer.mark({});
    viewerMark(null);
    $('cadTip').hidden = true;
    if (RIBBON.slice(1, 4).flatMap(([, list]) => list).some(([n]) => n === id)) select([]);  // 次の命令に、前の選択を持ち越さない
    showPrompt();
    glow();
  }

  // ---- 入力 ------------------------------------------------------------------
  function typed(t) {  // 打った点。[x, y, z] か null（読めない）
    const w = wait, from = w.from, flat = w.flat;  // flat: 正面に描くので、x,z の順に打つ
    const absolute = t.startsWith('#'), relative = t.startsWith('@');
    const body = t.replace(/^[#@]/, '');
    let v = body.split(',').map((s) => s.trim() === '' ? NaN : Number(s));
    const polar = body.match(/^([-\d.]+)<([-\d.]+)$/);
    if (polar) v = [polar[1] * Math.cos(polar[2] * Math.PI / 180), polar[1] * Math.sin(polar[2] * Math.PI / 180)];
    if (v.length === 1 && Number.isFinite(v[0]) && from && mouse) {  // 数だけ: マウスの向きへその距離
      const to = locate(), d = to && sub(to, from);
      if (!d || size(d) < 1e-6) return null;
      return add(from, d.map((k) => round(k / size(d) * v[0], 1e-4)));
    }
    if (v.length < 2 || v.length > 3 || !v.every(Number.isFinite)) return null;
    const level = flat ? [v[0], 0, v[1]] : [v[0], v[1], v[2] ?? 0];
    if (from && !absolute || relative && base) return add(from || base, level);
    return flat ? level : [v[0], v[1], v[2] ?? (w.any ? 0 : w.level ?? 0)];
  }

  function enter(raw) {
    if (busy || !ready) { later.push(raw); $('cadInput').value = ''; return; }
    const t = raw.trim(), w = wait;
    $('cadInput').value = '';
    if (!w) {
      const id = COMMANDS.get((t || repeat).toUpperCase());
      if (id) { say('コマンド: ' + id); run(id); } else if (t) say('「' + t + '」という命令はありません（HELP で一覧）', 'rkBad');
      return;
    }
    const key = t.toUpperCase();
    if (w.keys && key in w.keys) { answer(key); return; }
    if (w.kind === 'parts') {
      if (key === 'ALL') { select(parts().map((p) => p.name)); return; }
      if (t && units().includes(unit(t))) { select([...selected, t]); return; }
      if (t) { say(t + ' という部品はありません（ALL で全部）', 'rkBad'); return; }
      if (picked().length < w.min) { say(w.min > 1 ? w.min + ' つ以上選んでください' : '部品を選んでください', 'rkBad'); return; }
      answer(true);
      return;
    }
    if (w.kind === 'text') {
      const name = t || w.def, bad = w.check(name);
      if (bad) say(bad, 'rkBad'); else answer(name);
      return;
    }
    if (w.found) { if (w.found.length) answer(true); else say((w.kind === 'edge' ? '辺' : '面') + 'をクリックしてください', 'rkBad'); return; }
    if (!t && w.def !== undefined) { answer(w.def); return; }
    if (!t && w.empty) { answer(null); return; }
    if (w.kind === 'point') {
      const p = t ? typed(t) : null;
      if (p) answer(p.map((v) => round(v, 1e-4))); else say('点は 10,20 のように入れてください', 'rkBad');
      return;
    }
    if (w.kind === 'number') {
      const d = /^d/i.test(t) && w.around, v = Number(t.replace(/^d/i, '')) / (d ? 2 : 1);
      if (t && check(v)) answer(v);
      else say('数を入れてください' + (w.min !== undefined ? '（' + w.min + (w.max ? '〜' + w.max : ' 以上') + '）' : ''), 'rkBad');
      return;
    }
    if (t) say('選べるのは ' + Object.keys(w.keys || {}).join('・'), 'rkBad');
  }

  const check = (v) => Number.isFinite(v) && !(wait.min !== undefined && v < wait.min) && !(wait.max !== undefined && v > wait.max) && !(wait.zero && Math.abs(v) < 0.001) && !(wait.whole && !Number.isInteger(v));

  // ---- マウス -----------------------------------------------------------------
  function step(at) {  // 目盛り。見えている大きさに合わせる
    if (!mode.snap) return 0.001;
    const mm = viewer.scaleAt(at) * 8;
    return [0.1, 0.5, 1, 5, 10, 50, 100].find((s) => s >= mm) || 500;
  }

  function locate() {  // マウスの指す点
    const w = wait, { x, y } = mouse, snap = mode.osnap && viewer.pickSnap(x, y);
    viewerMark(snap);
    if (snap && !w.flat) return snap.point.map((v) => round(v, 1e-4));
    let level = [0, 0, 0];
    if (w.plane === 'y') level = [0, 0, 0];
    else if (w.from) level = [0, 0, w.level];
    else {  // 最初の点は、指している上向きの面の高さに置ける
      const h = viewer.hit(x, y);
      const face = h && viewer.pickFace(x, y);
      if (face && face.normal[2] > 0.999) level = [0, 0, round(face.point[2], 1e-3)];
    }
    let p = viewer.onPlane(x, y, level, w.plane || 'z');
    if (!p) return null;
    const s = step(p);
    p = p.map((v, i) => i === (w.plane === 'y' ? 1 : 2) ? (w.plane === 'y' ? 0 : level[2]) : round(v, s));
    if (mode.ortho && w.from && !w.sized) {
      const [a, b] = w.plane === 'y' ? [0, 2] : [0, 1];
      if (Math.abs(p[a] - w.from[a]) >= Math.abs(p[b] - w.from[b])) p[b] = w.from[b]; else p[a] = w.from[a];
    }
    return p;
  }

  function viewerMark(snap) {
    $('cadSnap').hidden = !snap;
    if (snap) { $('cadSnap').style.left = snap.x + 'px'; $('cadSnap').style.top = snap.y + 'px'; $('cadSnap').dataset.kind = snap.kind; }
  }

  function measure() {  // マウスで決める数
    const w = wait, { x, y } = mouse;
    if (w.idle) return null;
    if (w.along) {
      const v = viewer.along(x, y, ...w.along);
      return round(v, step(w.along[0]));
    }
    const at = w.around || w.spin, p = at && viewer.onPlane(x, y, at, 'z');
    if (!p) return null;
    if (w.spin) return round(Math.atan2(p[1] - at[1], p[0] - at[0]) * 180 / Math.PI, mode.snap ? 5 : 0.1);
    const snap = mode.osnap && viewer.pickSnap(x, y);
    viewerMark(snap);
    const q = snap ? snap.point : p, r = Math.hypot(q[0] - at[0], q[1] - at[1]);
    return snap ? round(w.minus ? Math.abs(r - w.minus) : r, 1e-3) : round(w.minus ? Math.abs(r - w.minus) : r, step(at));
  }

  function move() {  // マウスが動いたか、聞くことが変わった
    const w = wait, tip = $('cadTip');
    if (!w || w.kind !== 'point' && w.kind !== 'number') viewerMark(null);
    if (!mouse || !on()) return;
    let words = '';
    if (!w || w.kind === 'parts') {
      const h = viewer.hit(mouse.x, mouse.y), name = h ? unit(h.object.userData.part.name) : '';
      if (name !== hover) { hover = name; glow(); }
      words = name + (name in groups() ? '（ブロック ' + groups()[name].block + '）' : '');
    } else if (w.kind === 'point') {
      const p = w.now = locate();
      if (p) {
        viewer.preview(w.preview ? w.preview(p) : []);
        words = (typeof w.tip === 'function' ? w.tip(p) + '  ' : '') + (w.tip ? '' : p.map(text).join(', '));
        $('cadAt').textContent = p.map((v) => v.toFixed(2)).join(', ');
      }
    } else if (w.kind === 'number') {
      const v = w.now = measure();
      if (v !== null && check(v)) { viewer.preview(w.preview ? w.preview(v) : []); words = (w.tip ?? '高さ ') + text(v); }
    } else if (w.kind === 'face') {
      w.now = viewer.pickFace(mouse.x, mouse.y);
      viewer.mark({ faces: [...(w.found || []), ...(w.now ? [w.now] : [])] });
    } else if (w.kind === 'spot') {
      const s = w.now = viewer.pickSpot(mouse.x, mouse.y, w.whole), p = s && viewer.parts.get(s.part);
      viewer.mark(!s ? {} : s.geometry ? { faces: [{ geometry: s.geometry, matrix: p.mesh.matrix }] } : { edges: [{ points: s.points.map((q) => q.clone().applyMatrix4(p.mesh.matrix)) }] });
      words = s ? s.part : '';
    } else if (w.kind === 'edge') {
      w.now = viewer.pickEdge(mouse.x, mouse.y);
      viewer.mark({ edges: [...w.found, ...(w.now ? [w.now] : [])] });
      words = w.now ? '' : '辺を指してください';
    }
    if (!w || w.kind !== 'point') {
      const p = viewer.onPlane(mouse.x, mouse.y, [0, 0, 0], 'z');
      if (p) $('cadAt').textContent = p.map((v) => v.toFixed(2)).join(', ');
    }
    tip.hidden = !words;
    tip.textContent = words;
    tip.style.left = Math.min(mouse.x + 16, $('view').clientWidth - 120) + 'px';
    tip.style.top = mouse.y + 18 + 'px';
  }

  function click(shift) {
    const w = wait;
    if (busy) return;
    if (!w || w.kind === 'parts') {
      const h = viewer.hit(mouse.x, mouse.y), name = h?.object.userData.part.name;
      if (!name) { if (!w && !shift) select([]); return; }
      const next = new Set(selected);
      if (next.has(name)) for (const n of inner(unit(name))) next.delete(n); else { if (!w && !shift && matchMedia('(pointer: fine)').matches) next.clear(); next.add(name); }
      select(next);
      return;
    }
    move();
    if (w.kind === 'point' && w.now) answer(w.now);
    else if (w.kind === 'number' && w.now !== null && w.now !== undefined && check(w.now)) answer(w.now);
    else if (w.kind === 'spot') { if (w.now) answer(w.now); }
    else if (w.now && (w.kind === 'face' || w.kind === 'edge')) {
      if (!w.found) { answer(w.now); return; }
      if (w.found.length && w.found[0].part !== w.now.part) { say('同じ部品の中から選んでください（' + w.found[0].part + '）', 'rkBad'); return; }
      const key = (f) => f.points ? f.points.map((p) => p.toArray().map((v) => v.toFixed(5)).join()).join() : f.point.join();
      const at = w.found.findIndex((f) => f.points ? key(f) === key(w.now) : f.geometry.index.array.join() === w.now.geometry.index.array.join());
      if (at >= 0) w.found.splice(at, 1); else w.found.push(w.now);
      say(w.found.length + (w.kind === 'edge' ? ' 本の辺' : ' つの面') + 'を選びました。よければ Enter');
      move();
    }
  }

  // ---- 選択 ------------------------------------------------------------------
  function select(names) {
    const list = [...names];
    selected.clear();
    for (const n of list.flatMap((n) => inner(unit(n)))) if (parts().some((p) => p.name === n)) selected.add(n);  // ブロックは、まとめて選ぶ
    glow();
    render();
    act.view.bomRender();
  }
  const glow = () => viewer.glow(selected, new Set(inner(hover)));

  // ---- 右の欄（部品、選んだ物、履歴）-----------------------------------------------
  function describe(e) {
    const of = e.of ? (Array.isArray(e.of) ? e.of.length > 2 ? e.of.length + ' 個' : e.of.join('・') : e.of) : e.op === 'import' ? e.names.length > 2 ? e.names.length + ' 個' : e.names.join('・') : e.name;
    const value = e.op === 'box' || e.op === 'wedge' ? e.size.map(text).join(' × ') : e.op === 'cylinder' ? 'φ' + text(e.r * 2) + ' × ' + text(e.h) : e.op === 'sphere' ? 'φ' + text(e.r * 2)
      : e.op === 'subtract' ? '− ' + e.by.join('・') : e.op === 'fillet' ? 'R' + text(e.r) + '・' + e.edges.length + ' 辺' : e.op === 'chamfer' ? 'C' + text(e.d) + '・' + e.edges.length + ' 辺'
        : e.op === 'press' ? (e.d > 0 ? '+' : '') + text(e.d) : e.op === 'rename' ? '→ ' + e.name : e.op === 'material' ? '→ ' + (materials().find((m) => m.id === e.material)?.title || e.material) : e.op === 'rotate' ? text(e.angle) + '°'
          : e.op === 'shell' ? '肉厚 ' + text(e.t) : e.op === 'scale' ? '× ' + text(e.by) : e.op === 'move' ? e.by.map(text).join(', ') : e.op === 'copy' || e.op === 'polar' ? '× ' + e.names.length / e.of.length : '';
    if (e.op === 'block') return TITLES.block + ' ' + e.name + '（' + of + '）';
    if (e.op === 'place') return TITLES.place + ' ' + e.name + '（' + e.block + '）';
    return TITLES[e.op] + ' ' + of + (value ? ' ' + value : '');
  }

  function field(title, value, set) {
    const input = el('input', { type: 'number', className: 'num', step: 'any', value: +(+value).toFixed(4) });
    input.setAttribute('aria-label', title);
    input.onchange = () => { if (Number.isFinite(input.valueAsNumber)) set(input.valueAsNumber); else input.value = value; };
    return input;
  }

  function history(e, i) {
    const d = doc(), failed = d.failed?.index === i;
    const replace = (next) => change((o) => ({ edits: o.edits.map((x, k) => k === i ? next : x) })).then((r) => { if (!r.ok) say(r.error, 'rkBad'); });
    const row = el('div', { className: 'item' + (failed ? ' bad' : ''), tabIndex: 0, title: failed ? d.failed.error : '押すと値を変えられます' },
      el('span', { textContent: (i + 1) + '. ' + describe(e) }),
      el('button', { type: 'button', textContent: '✕', title: 'この編集を取り消す（後の編集は残る）', onclick: (k) => { k.stopPropagation(); open.clear(); change((o) => ({ edits: o.edits.filter((_, n) => n !== i) })).then((r) => { if (!r.ok) say(r.error, 'rkBad'); }); } }));
    const box = el('div', { className: 'cadFields', hidden: !open.has(i) });
    row.onclick = () => { if (open.has(i)) open.delete(i); else open.add(i); box.hidden = !open.has(i); };
    row.onkeydown = (k) => { if (k.key === 'Enter' && k.target === row) row.onclick(); };
    if (failed) box.append(el('div', { className: 'rkBad', textContent: d.failed.error }));
    for (const [key, value] of Object.entries(e)) {
      if (!(key in FIELDS)) continue;
      const title = e.op === 'scale' && key === 'by' ? '倍率' : e.op === 'fillet' && key === 'r' ? '丸みの半径' : e.op === 'block' && key === 'at' ? '基点' : FIELDS[key];
      if (typeof value === 'number') box.append(el('div', { className: 'edRow' }, el('span', { textContent: title }), field(title, value, (v) => replace({ ...e, [key]: v }))));
      else if (Array.isArray(value) && value.length === 3 && value.every((v) => typeof v === 'number')) {
        box.append(el('div', { className: 'cadThree' }, el('span', { textContent: title }), ...value.map((v, n) => field(title + ' ' + 'XYZ'[n], v, (x) => replace({ ...e, [key]: value.map((o, k) => k === n ? x : o) })))));
      }
    }
    if (e.op === 'insert') {
      for (const [key, value] of Object.entries(e.spec.params)) {
        const p = act.param(e.spec.part, key), set = (v) => replace({ ...e, spec: { ...e.spec, params: { ...e.spec.params, [key]: v } } });
        const input = p?.type === 'choice' ? el('select', {}, ...p.options.map((o) => el('option', { value: o, textContent: o, selected: o === value }))) : field(p?.title || key, value, set);
        if (p?.type === 'choice') input.onchange = () => set(input.value);
        box.append(el('div', { className: 'edRow' }, el('span', { textContent: p?.title || key }), input));
      }
    }
    if (!box.children.length) box.append(el('div', { className: 'edHint', textContent: '変えられる値はありません' }));
    return [row, box];
  }

  function render() {
    const d = doc();
    for (const id of ['secParts', 'secPick', 'secHistory']) $(id).hidden = !d || id === 'secPick' && !selected.size || id === 'secHistory' && (!d.edits.length || !on());
    showPrompt();
    if (!d) return;
    $('partCount').textContent = d.parts.length || '';
    const materialOf = (name) => materials().find((m) => m.id === d.parts.find((p) => p.name === name)?.material)?.title || '';
    const line = (name, names, note, child) => {  // 部品か、ブロックの配置の 1 行
      const shapes = names.map((n) => viewer.parts.get(n)).filter(Boolean), state = shapes[0]?.state || 0, sel = selected.has(names[0]), block = !child && name in groups();
      const eye = el('button', { type: 'button', textContent: ['●', '◐', '○'][state], title: ['表示中。押すと半透明', '半透明。押すと隠す', '隠している。押すと表示'][state],
        onclick: (e) => { e.stopPropagation(); for (const s of shapes) s.state = (state + 1) % 3; viewer.apply(); render(); } });
      const row = el('div', { className: 'item' + (sel ? ' sel' : '') + (child ? ' child' : ''), tabIndex: 0, title: block ? 'ブロック ' + groups()[name].block + '（部品 ' + names.length + ' 個）の配置' : name, onclick: (e) => {
        if (wait && wait.kind !== 'parts') return;
        const many = wait || e.ctrlKey || e.shiftKey, next = new Set(many ? selected : []);
        if (sel && (many || picked().length === 1)) for (const n of inner(unit(names[0]))) next.delete(n); else next.add(names[0]);
        select(next);
      } }, eye, ...(block ? [el('button', { type: 'button', textContent: wide.has(name) ? '▾' : '▸', title: '中の部品を見る', onclick: (e) => { e.stopPropagation(); if (!wide.delete(name)) wide.add(name); render(); } })] : []),
      el('span', { textContent: (block ? '🧩 ' : '') + name }), el('small', { textContent: note }));
      row.onkeydown = (e) => { if (e.key === 'Enter' && e.target === row) row.click(); };
      return row;
    };
    $('partList').replaceChildren(...units().flatMap((u) => {
      const g = groups()[u];
      if (!g) return [line(u, [u], d.titles[u] || materialOf(u))];
      return [line(u, g.parts, g.block + '・' + g.parts.length + ' 個'), ...(wide.has(u) ? g.parts.map((n, i) => line(n, [n], d.titles[d.blocks[g.block].parts[i]] || materialOf(n), true)) : [])];
    }));
    if (!d.parts.length) $('partList').append(el('div', { className: 'edHint', textContent: 'まだ何もありません。上のボタンで形を描くか、右の 🤖 AI に頼んでください。' }));
    const chosen = d.parts.filter((p) => selected.has(p.name)), of = picked();
    if (chosen.length) {
      const p = chosen[0], g = of.length === 1 && groups()[of[0]], name = of[0], line = (k, v) => el('div', { className: 'rkCheckRow' }, el('span', { textContent: k }), el('span', { textContent: v }));
      const edit = (e) => change((o) => ({ edits: [...o.edits, e] }), true).then((r) => { if (!r.ok) say(r.error, 'rkBad'); return r.ok; });
      const material = el('select', { disabled: !on() }, ...(chosen.every((q) => q.material === p.material) ? [] : [el('option', { value: '', textContent: '（いろいろ）' })]), ...materials().map((m) => el('option', { value: m.id, textContent: m.title })));
      if (chosen.every((q) => q.material === p.material)) material.value = p.material;
      material.setAttribute('aria-label', '選んだ部品の材質');
      material.onchange = () => { if (material.value) edit({ op: 'material', of, material: material.value }); };
      const rows = [el('div', { className: 'edRow' }, el('span', { textContent: '材質' }), material)];
      if (of.length === 1) {
        const input = el('input', { className: 'txt', value: name, maxLength: 40, spellcheck: false, disabled: !on() });
        input.setAttribute('aria-label', g ? '配置の名前' : '部品の名前');
        input.onchange = async () => {
          const to = input.value.trim();
          if (to && to !== name && await edit({ op: 'rename', of: name, name: to })) select(groups()[to]?.parts || [to]); else input.value = name;
        };
        rows.unshift(el('div', { className: 'edRow' }, el('span', { textContent: '名前' }), input));
        if (g) rows.push(line('ブロック', g.block), line('中の部品', g.parts.length + ' 個'), el('div', { className: 'pickRow' },
          ...[['📍 同じ物を置く', () => run('INSERT', g.block)], ['💥 分解', () => run('EXPLODE')]].map(([t, go]) => el('button', { type: 'button', textContent: t, disabled: !on() || !!command, onclick: go }))));
        else rows.push(line('外形', p.size.map(text).join(' × ') + ' mm'), ...(p.min ? [line('最小の角', p.min.map(text).join(', '))] : []), line('体積', (p.volume / 1000).toPrecision(4) + ' cm³'), ...coil(p).map(([k, v]) => line(k, v)));
      }
      rows.push(line('質量', (chosen.reduce((a, q) => a + q.mass, 0) * 1000).toPrecision(4) + ' g'));
      $('pickTitle').textContent = g ? '選んだブロック' : of.length > 1 ? '選んだ物（' + of.length + ' 個）' : '選んだ部品';
      $('pickBody').replaceChildren(...rows);
    }
    $('historyList').replaceChildren(...d.edits.flatMap(history));
  }

  function coil(p) {  // 標準部品から置いたばねの、密着長とばね定数。式は catalog.py の spring_solid、spring_rate と同じ
    const d = doc(), e = d.edits.find((x) => x.op === 'insert' && x.name === p.name && x.spec?.part === 'spring');
    if (!e || d.edits.some((x) => ['scale', 'union', 'subtract', 'intersect', 'fillet', 'chamfer', 'press', 'shell'].includes(x.op) && [x.of].flat().includes(p.name))) return [];  // 形を変えた物は、計算が合わない
    const { wire_d: w, outer_d: o, coils: n } = e.spec.params, shear = materials().find((m) => m.id === p.material)?.shear;
    return [['密着長', text(w * (n + 3)) + ' mm'], ['ばね定数', shear ? (shear * w ** 4 / (8 * (o - w) ** 3 * n)).toPrecision(4) + ' N/mm' : 'この材質では計算できない']];
  }

  // ---- つなぐ -----------------------------------------------------------------
  $('cadRibbon').prepend(...RIBBON.map(([title, list]) => el('div', { className: 'rbGroup' },
    el('div', { className: 'rbButtons' }, ...list.map(([id, icon, name, note, short]) => {
      const b = el('button', { type: 'button', title: name + '（' + (short && short.length < id.length ? short + ' か ' : '') + id + '）\n' + note, onclick: () => { say('コマンド: ' + id); run(id); } }, el('i', { textContent: icon }), el('span', { textContent: name }));
      b.dataset.cmd = id;
      return b;
    })), el('small', { textContent: title }))));
  $('cadUndo').onclick = () => act.undo();
  $('cadRedo').onclick = () => act.redo();
  for (const [id, key] of [['cadSnapOn', 'snap'], ['cadOrthoOn', 'ortho'], ['cadOsnapOn', 'osnap']]) $(id).onclick = () => { mode[key] = $(id).classList.toggle('on'); move(); };

  const canvas = $('view');
  let down = null, queued = false;
  canvas.addEventListener('pointerdown', (e) => { down = { x: e.clientX, y: e.clientY, button: e.button }; });
  canvas.addEventListener('pointermove', (e) => {
    const r = canvas.getBoundingClientRect();
    mouse = { x: e.clientX - r.left, y: e.clientY - r.top };
    if (e.buttons || queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; if (!busy) move(); });
  });
  canvas.addEventListener('pointerleave', () => { $('cadTip').hidden = true; viewerMark(null); if (hover) { hover = ''; glow(); } });
  canvas.addEventListener('pointerup', (e) => {
    if (!down || !on() || Math.hypot(e.clientX - down.x, e.clientY - down.y) > 4) return;  // 動かしたなら、見回しただけ
    const r = canvas.getBoundingClientRect();
    mouse = { x: e.clientX - r.left, y: e.clientY - r.top };
    if (down.button === 0) click(e.shiftKey || e.ctrlKey);
    else if (down.button === 2 && !busy) enter($('cadInput').value);
    down = null;
  });
  canvas.addEventListener('contextmenu', (e) => e.preventDefault());

  const input = $('cadInput');
  input.onkeydown = (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); enter(input.value); }
  };
  addEventListener('keydown', (e) => {
    if (!on() || act.blocked()) return;
    const free = e.target === document.body || e.target === canvas || e.target === input;
    if (!free) return;
    const key = e.key.toLowerCase();
    if ((e.ctrlKey || e.metaKey) && (key === 'z' || key === 'y')) {
      if (e.target === input && input.value) return;
      e.preventDefault();
      if (!busy && !command) { if (key === 'y' || e.shiftKey) act.redo(); else act.undo(); }
      return;
    }
    if (e.key === 'Escape') { cancel(); return; }
    const toggle = { F3: 'cadOsnapOn', F8: 'cadOrthoOn', F9: 'cadSnapOn' }[e.key];
    if (toggle) { e.preventDefault(); $(toggle).click(); return; }
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === 'Delete' && !input.value && selected.size && !command) { run('ERASE'); return; }
    if (e.target !== input && (e.key.length === 1 || e.key === 'Enter')) {  // どこで打っても、コマンド行に入る
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); enter(input.value); } else input.focus();
    }
  });

  // 左下の軸の向き（UCS アイコン）
  viewer.onDraw = () => {
    const e = viewer.camera.matrixWorldInverse.elements;
    [[0, 1], [8, -1], [4, 1]].forEach(([c, sign], i) => {
      const x = 32 + e[c] * sign * 22, y = 32 - e[c + 1] * sign * 22, g = $('ucs').children[i];
      g.children[0].setAttribute('x2', x);
      g.children[0].setAttribute('y2', y);
      g.children[1].setAttribute('x', 32 + (x - 32) * 1.3);
      g.children[1].setAttribute('y', 32 + (y - 32) * 1.3 + 3);
    });
  };

  return {
    begin() { ready = true; if (doc()) catchUp(); else later.length = 0; },  // 最初の図面ができた
    say, run, select, render,
    busy: () => busy || !!command,
    changed() {  // 図面が替わったか、部品が増減した
      const names = new Set(parts().map((p) => p.name));
      for (const n of [...selected]) if (!names.has(n)) selected.delete(n);
      hover = '';
      glow();
      render();
      act.view.render();
    },
    chosen: () => selected,
    stop() { if (command) cancel(); open.clear(); selected.clear(); },
  };
}
