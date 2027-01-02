// Charon Rocky の画面。設計の正本はサーバーが持ち、ここは「今いじっている下書き」だけを持つ。
import { Viewer, Matrix4, thumbnail } from './viewer.js';
import { startCad } from './cad.js';
import { startChat } from './chat.js';
import { startLook } from './look.js';
import { guess } from './guess.js';
import { startMarks } from './marks.js';
import { startBom } from './bom.js';
import { startMotion } from './motion.js';
import { askPhoto } from './photo.js';

const $ = (id) => document.getElementById(id);
const el = (tag, props = {}, ...children) => {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...children);
  return e;
};

let catalog = null;
let designs = [];
let core = { online: false, url: '' };
let draft = null;     // { name, base, versions, part, material, params, shown } shown = 開いている版
let build = null;     // 表示中の形（下書きと一致しているときだけ保存できる）
let building = 0;     // 最後に頼んだ組み立ての番号
let buildTimer = 0;
let busy = false;     // 保存・配置の最中
let viewer = null;
let chat = null;
let cad = null;
let made = null;      // 開いている図面（sheet）。AI が作った物と、手で描いた物。draft とどちらか一方だけ
let sent = null;      // AI に頼んだときの図面 { id, from }。結果が気に入らなければ、元に戻すで帰れる
let past = { name: '', versions: [] };  // 最後に読んだ設計の版の一覧
let request = null;   // Core の AI からの依頼 { text, boxes, read, assumed, notes }

async function api(path, body) {
  let r;
  try {
    r = await fetch('api/' + path, body === undefined ? {} :
      { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  } catch (e) { throw new Error('Rocky のサーバーにつながりません'); }
  const reply = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(reply.error || '失敗しました（' + r.status + '）');
  return reply;
}

function say(text, bad) {
  $('asStatus').textContent = text;
  $('asStatus').classList.toggle('rkBad', !!bad);
}

// .glb を取ってくる。sha（中身の印）が同じ物は一度だけ。
const glbs = new Map();
async function glb(sha, path) {
  if (sha && glbs.has(sha)) return glbs.get(sha);
  const r = await fetch(path);
  if (!r.ok) throw new Error('形を読めません');
  const data = await r.arrayBuffer();
  if (sha) glbs.set(sha, data);
  while (glbs.size > 600) glbs.delete(glbs.keys().next().value);
  return data;
}

const partOf = (id) => catalog.parts.find((p) => p.id === id);
const specOf = (d) => ({ part: d.part, material: d.material, params: d.params });
const same = (a, b) => a.part === b.part && a.material === b.material &&
  Object.keys(a.params).every((k) => a.params[k] === b.params[k]);
// Core へ送れる、保存した版
const saved = () => made ? changed(made) ? null : made.file ? { name: made.file.name, version: made.file.shown, parts: made.parts.length }
  : made.saved ? { name: made.home, version: made.saved, parts: made.parts.length } : null
  : draft && draft.shown && !dirty() ? { name: draft.name, version: draft.shown, parts: 1 } : null;
// guessed: 画面で先に作った形のまま（正しい計算を待っている）。
// 図面。base は元の形（依頼 { job } か保存した版 { design, version }。無ければ何もない所から）、values は変えた寸法、edits は手で加えた編集（rocky/solid.py の命令）。
const sheet = (more) => {
  const d = { title: '新しい図面', base: null, status: 'done', material: 'steel', params: [], values: {}, edits: [], parts: [], items: [], blocks: {}, groups: {}, checks: [], unchecked: [], failed: null, home: '', titles: {}, motion: null, undo: [], redo: [], guessed: false, ...more };
  return { ...d, kept: stateOf(d) };
};
const stateOf = (d) => JSON.stringify([d.title, d.values, d.edits]);
const changed = (d) => d.base ? stateOf(d) !== d.kept : d.edits.length > 0;
const dirty = () => made ? changed(made) : !!draft && !(draft.shown && draft.saved && same(draft, draft.saved));

// ---- 表示 -----------------------------------------------------------------
function showTab(name) {
  for (const b of document.querySelectorAll('.sbTab')) b.classList.toggle('active', b.dataset.tab === name);
  for (const n of ['Scene', 'Editor', 'Physics']) $('pane' + n).hidden = n !== name;
}

function row(text, note, selected, run) {
  const e = el('div', { className: 'item' + (selected ? ' sel' : ''), tabIndex: 0, onclick: run },
    el('span', { textContent: text }), el('small', { textContent: note, title: note }));
  e.onkeydown = (k) => { if (k.key === 'Enter') run(); };
  return e;
}

function renderLists() {
  const q = $('designFilter').value.trim().toLowerCase();
  const shown = designs.filter((d) => (d.name + d.title).toLowerCase().includes(q));
  const name = draft ? draft.base && draft.name : made?.file?.name || made?.home;
  const open = draft?.shown || made?.file?.shown || made?.saved;
  $('designCount').textContent = designs.length || '';
  $('designList').replaceChildren(...shown.map((d) =>
    {
    const e = row((partOf(d.part)?.icon || '🤖') + ' ' + d.name, 'v' + d.latest, name === d.name, () => openDesign(d.name));
    e.title = d.title || partOf(d.part)?.title || '';
    return e;
  }));
  if (!shown.length) $('designList').append(el('div', { className: 'edHint', textContent: designs.length ? '見つかりません' : 'まだ保存した設計はありません' }));
  $('versionList').replaceChildren(...(name && name === past.name ? past.versions : []).slice().reverse().map((v) =>
    row('v' + v.version, new Date(v.created).toLocaleString('ja-JP', { dateStyle: 'short', timeStyle: 'short' }) + (v.note ? '・' + v.note : ''),
      v.version === open, () => openDesign(name, v.version))));
}

function renderHead() {
  const on = !!draft;
  $('vhTitle').textContent = on ? draft.name : made ? made.title || 'AI が作っている物' : '部品を選んでください';
  const place = made?.file ? made.file.name + ' v' + made.file.shown : made?.saved ? made.home + ' v' + made.saved : '';
  $('vhCam').textContent = made ? made.status === 'running' ? '途中の形' : made.failed ? '当てられない編集があります（保存できません）' : place ? place + (changed(made) ? ' から変更あり（未保存）' : '')
    : !made.base && !made.edits.length ? '' : made.base && !made.savable && !changed(made) ? '未完成の形（保存できません）' : '未保存' + (made.home ? '（' + made.home + ' の続き）' : '') + (made.status !== 'done' ? '・合わない所あり' : '') : !on ? '' : !draft.base ? '未保存' : 'v' + draft.shown + (dirty() ? ' から変更あり（未保存）' : '');
  for (const k of ['vhTitle', 'vhCam']) $(k).title = $(k).textContent;  // 狭いと末尾を省くので
  $('save').disabled = busy || (made ? made.status === 'running' || !!made.failed || !made.parts.length || !changed(made) && (made.file ? made.file.shown === past.versions.length : !made.savable || !!made.saved)
    : !on || !dirty() && draft.shown === draft.base || !build || !build.ok);
  const ready = !!saved();
  $('step').disabled = !ready;
  $('newDoc').disabled = busy;
  $('export').disabled = $('place').disabled = busy || !ready || !core.online;
  $('place').title = !core.online ? 'Charon Core につながっていません' : !ready ? '先に保存してください' : '保存した版を、Core で開いているシーンに置く';
  document.title = (on ? draft.name + (dirty() ? ' *' : '') + ' - ' : made?.title ? made.title + (changed(made) ? ' *' : '') + ' - ' : '') + 'Charon Rocky';
}

function renderInspector() {
  const on = !!draft || !!made;
  $('inspectEmpty').hidden = on;
  for (const id of ['secPart', 'secSize', 'secCheck']) $(id).hidden = !on || !!made && id === 'secSize' && !made.params.length || !!made && id === 'secCheck' && !made.parts.length;
  $('titleRow').hidden = !made;
  $('materialRow').hidden = !!made;
  $('toSolid').hidden = !draft;
  if (!on) return;
  if (made) {
    $('partTitle').textContent = '図面';
    $('partNote').textContent = made.status === 'running' ? 'AI が作っています。できるまで編集できません。' : '';
    $('docTitle').value = made.title;
    $('docTitle').disabled = made.status === 'running';
    $('name').value = made.file?.name || made.home || '';
    $('name').placeholder = '保存するときに付けます';
    $('name').disabled = true;
    $('params').replaceChildren(...made.params.map((p) => {
      const now = made.values[p.name] ?? p.value;
      const input = el('input', { type: 'number', className: 'num', step: 'any', value: +now.toFixed(4), disabled: made.status === 'running' });
      input.setAttribute('aria-label', p.title || p.name);
      input.onchange = async () => {
        const v = input.valueAsNumber;
        if (!Number.isFinite(v)) { input.value = now; return; }
        const r = await change((d) => ({ values: { ...Object.fromEntries(Object.entries(d.values).filter(([n]) => n !== p.name)), ...(v === p.value ? {} : { [p.name]: v }) } }));
        if (!r.ok) { cad.say((p.title || p.name) + ' を ' + v + ' にできません: ' + r.error, 'rkBad'); input.value = now; }
      };
      return el('div', { className: 'edRow' + (p.source === 'assumed' && now === p.value ? ' rkWarn' : ''), title: p.name + (p.source === 'assumed' ? '（AI が決めた寸法）' : '') }, el('span', { textContent: p.title || p.name }), input);
    }),
    ...(made.unchecked.length ? [el('div', { className: 'edHint rkWarn', textContent: '確かめていない寸法: ' + made.unchecked.join('、') })] : []));
    return;
  }
  const part = partOf(draft.part);
  $('partTitle').textContent = part.icon + ' ' + part.title;
  $('partNote').textContent = part.note || '';
  $('name').value = draft.name;
  $('name').disabled = !!draft.base;  // 保存後の名前は版の置き場所なので変えない
  $('material').value = draft.material;
  $('params').replaceChildren(...part.params.map((p) => {
    let input;
    if (p.type === 'choice') {
      input = el('select', {}, ...p.options.map((o) => el('option', { value: o, textContent: o })));
      input.value = draft.params[p.key];
      input.onchange = () => setParam(p.key, input.value);
    } else {
      input = el('input', { type: 'number', className: 'num', min: p.min, max: p.max, step: 'any', value: draft.params[p.key] });
      input.oninput = () => {
        const v = input.valueAsNumber;
        const ok = Number.isFinite(v) && v >= p.min && v <= p.max && (p.type !== 'int' || Number.isInteger(v));
        input.classList.toggle('bad', !ok);
        if (ok) setParam(p.key, v);
        else holdBuild(p.title + 'は ' + p.min + '〜' + p.max + ' ' + p.unit + (p.type === 'int' ? ' の整数' : '') + 'で入れてください');
      };
      input.onkeydown = (e) => {  // 上下キーは部品ごとの刻みで動かす
        const sign = { ArrowUp: 1, ArrowDown: -1 }[e.key];
        if (!sign) return;
        e.preventDefault();
        const v = (Number.isFinite(input.valueAsNumber) ? input.valueAsNumber : p.default) + sign * p.step;
        input.value = +Math.min(p.max, Math.max(p.min, v)).toFixed(4);
        input.oninput();
      };
    }
    input.setAttribute('aria-label', p.title);
    const r = el('div', { className: 'edRow' }, el('span', { textContent: p.title }), input);
    if (p.unit) r.dataset.unit = p.unit;
    return r;
  }));
}

function renderRequest() {
  $('secRequest').hidden = !request;
  if (!request) return;
  $('requestText').textContent = '「' + request.text + '」';
  const line = (label, list, cls) => list?.length ? [el('div', { className: cls || '' }, el('b', { textContent: label }), list.join('、'))] : [];
  $('requestInfo').replaceChildren(...line('読み取り: ', request.read), ...line('標準のまま: ', request.assumed, 'rkWarn'),
    ...(request.notes || []).map((n) => el('div', { className: 'rkWarn', textContent: '⚠ ' + n })),
    ...line('入れ替える仮の箱: ', request.boxes));
}

function renderBuild() {
  const b = build;
  const line = (k, v) => el('div', {}, el('span', { textContent: k }), el('span', { textContent: v }));
  const mass = (kg) => kg >= 1 ? kg.toFixed(3) + ' kg' : (kg * 1000).toPrecision(4) + ' g';
  if (made) {
    const text = (p) => p.size.map((v) => +v.toFixed(2)).join(' × ') + ' mm', many = made.parts.length > 3;
    const box = viewer?.rest, all = box ? ['x', 'z', 'y'].map((a) => +((box.max[a] - box.min[a]) * 1000).toFixed(1)).join(' × ') + ' mm' : '';
    $('sizeLabel').textContent = many ? '全体 ' + all + '（' + made.parts.length + ' 個）' : made.parts.map((p) => (made.parts.length > 1 ? p.name + ' ' : '') + text(p)).join(' ／ ');
    $('sizeLabel').hidden = !$('showSize').checked || !made.parts.length;
    const total = (key) => made.parts.reduce((a, p) => a + p[key], 0);
    if (!made.parts.length) $('measure').textContent = '部品がありません';
    else {
      $('measure').replaceChildren(...(many ? [line('部品', made.parts.length + ' 個'), line('全体の外形', all), line('体積の合計', (total('volume') / 1000).toPrecision(4) + ' cm³'), line('質量の合計', mass(total('mass')))]
        : made.parts.flatMap((p) => [...(made.parts.length > 1 ? [el('b', { textContent: p.name })] : []),
          line('外形', text(p)), line('体積', (p.volume / 1000).toPrecision(4) + ' cm³'), line('質量', mass(p.mass))])));
    }
    $('measure').title = '';
    const hand = made.checks.length ? [] : made.parts.filter((p) => 'valid' in p), broken = hand.filter((p) => !p.valid);
    const checks = hand.length ? broken.length ? broken.map((p) => ({ ok: false, part: p.name, name: '形が壊れています', got: '' })) : [{ ok: true, name: '形が壊れていない', got: made.parts.length + ' 個' }] : made.checks;
    const good = checks.filter((c) => c.ok);
    $('checks').replaceChildren(...[...checks.filter((c) => !c.ok), ...(good.length > 30 ? [{ ok: true, name: '合格', got: good.length + ' 項目' }] : good)].map((c) => el('div', { className: 'rkCheckRow ' + (c.ok ? 'rkOk' : 'rkBad') },
      el('span', { textContent: c.ok ? '✓' : '✗' }), el('span', { textContent: (made.parts.length > 1 && c.part ? c.part + ' ' : '') + c.name }), el('span', { textContent: c.got }))));
    return;
  }
  if (b) {
    const size = b.size.map((v) => +v.toFixed(2)).join(' × ') + ' mm';
    $('sizeLabel').textContent = size;
    $('measure').replaceChildren(line('外形', size), line('体積', (b.volume / 1000).toPrecision(4) + ' cm³'), line('質量', mass(b.mass)),
      line('重心のずれ', b.centerOffset + ' mm'), line('三角形', b.triangles.toLocaleString()));
    $('measure').title = '重心のずれ = 実際の重心と、Core が使う重心（穴を埋めた形）との距離';
    $('checks').replaceChildren(...b.checks.map((c) => el('div', { className: 'rkCheckRow ' + (c.ok ? 'rkOk' : 'rkBad') },
      el('span', { textContent: c.ok ? '✓' : '✗' }), el('span', { textContent: c.name }), el('span', { textContent: c.text }))));
  } else {
    $('measure').textContent = draft ? '―' : '部品がありません';
    $('checks').textContent = '―';
  }
  $('sizeLabel').hidden = !b || !$('showSize').checked;
}

function fail(text) {
  $('viewError').textContent = text;
  $('viewError').hidden = !text;
}

// ---- 形を作る ---------------------------------------------------------------
function holdBuild(reason) {  // 数が足りない間は、古い形のまま保存させない
  clearTimeout(buildTimer);
  building++;
  build = null;
  working('');
  $('loading').hidden = true;
  fail(reason);
  renderBuild();
  renderHead();
}

function setParam(key, value) {
  draft.params[key] = value;
  build = null;
  renderHead();
  clearTimeout(buildTimer);
  buildTimer = setTimeout(() => rebuild(true), 120);
}

async function rebuild(keepView) {
  clearTimeout(buildTimer);
  const mine = ++building;
  fail('');
  const text = catalog.kernelReady ? '形を作っています…' : '形状エンジンを準備しています（初回は少し待ちます）…';
  if (keepView && viewer?.parts.size) working(text);  // 前の形を見せたまま待つ
  else { $('loadingText').textContent = text; $('loading').hidden = false; }
  try {
    const b = await api('build', specOf(draft));
    const glb = await (await fetch('api/builds/' + b.key + '/part.glb')).arrayBuffer();
    if (mine !== building) return;  // もっと新しい寸法を頼んだ
    catalog.kernelReady = true;
    build = b;
    if (viewer) { viewer.drawing = false; viewer.show([{ name: draft.name, buffer: glb, key: b.key }], keepView); }
    if (!b.ok) fail('検査に通っていない項目があります。インスペクターの「検査」を確かめてください');
  } catch (e) {
    if (mine !== building) return;
    build = null;
    fail(e.message);
  }
  working('');
  $('loading').hidden = true;
  renderBuild();
  renderHead();
}

// ---- 設計 ------------------------------------------------------------------
// 開いている版と Core からの依頼を住所に残す（読み直しても続けられる）。
function setHash() {
  const q = new URLSearchParams();
  const name = draft?.shown ? draft.name : made?.file?.name || made?.saved && made.home;
  if (name) { q.set('design', name); q.set('v', draft?.shown || made.file?.shown || made.saved); }
  if (request) { q.set('request', request.text); for (const b of request.boxes) q.append('box', b); }
  history.replaceState(null, '', q.size ? '#' + q : location.pathname);
}

async function mayLeave(ai) {  // ai: AI に別の物を頼む。図面は「元に戻す」で帰れるので聞かない
  return !dirty() || ai && !!made || await uiConfirm('保存していない変更があります。捨ててよいですか？');
}

// ---- 図面 ------------------------------------------------------------------
function setSheet(d, keepView) {
  clearTimeout(buildTimer);
  building++;
  draft = build = null;
  made = d;
  working('');
  $('loading').hidden = true;
  fail('');
  $('cadRibbon').hidden = $('cadLine').hidden = false;
  if (viewer) { viewer.drawing = true; viewer.show(tinted(d), keepView); }
  renderSheet();
  setHash();
  if (d.guessed) confirm();
  const home = d.home;
  if (home && past.name !== home) api('designs/' + encodeURIComponent(home)).then((v) => { past = v; renderLists(); renderHead(); }, () => {});
}

// 同じブロックから置いた物は、同じ色にする。外形も付ける
function tinted(d) {
  const from = new Map(Object.values(d.groups).flatMap((g) => g.parts.map((n, i) => [n, g.block + '/' + i]))), order = new Map();
  return d.items.map((item, i) => {
    const key = from.get(item.name) || item.name;
    if (!order.has(key)) order.set(key, order.size);
    return { ...item, tint: order.get(key), span: d.parts[i]?.min ? d.parts[i] : null };
  });
}

function renderSheet() {
  renderInspector();
  renderLists();
  renderBuild();
  renderHead();
  if (made) chat.keepPins(JSON.stringify([made.base, made.values, made.edits]));
  cad?.changed();
  renderPalette();
}

// 次に AI へ頼むとき、どれを直すか。依頼の結果のままなら依頼の続き、手で直したなら今の図面。
function aim() { chat.adopt(made.base?.job && !changed(made) ? made.base.job : made.parts.length ? { title: made.title } : null); }

function freshSheet() {
  chat.left();
  setSheet(sheet({}));
  chat.adopt(null);
  api('solid', { base: null, edits: [] }).catch((e) => cad?.say(e.message, 'rkBad'));  // 最初の形を待たせないよう、先に準備する
}

async function newSheet() {
  if (busy || !await mayLeave()) return;
  cad?.stop();
  freshSheet();
  showTab('Editor');
}

const jobSheet = (j) => sheet({ id: j.id, title: j.title || '', base: { job: j.id }, status: j.status, material: j.material || 'steel', params: j.params || [], edits: j.edits || [], parts: j.parts, blocks: j.blocks || {}, groups: j.groups || {},
  checks: j.checks || [], unchecked: j.unchecked || [], titles: j.titles || {}, motion: j.motion || null, savable: j.savable, saved: j.saved, home: j.home });

// AI の依頼の形（途中の物も）を出す。
function showJob(j, files, keepView) {
  const from = sent?.id === j.id ? sent.from : null;
  cad?.stop();
  setSheet({ ...jobSheet(j), guessed: j.status !== 'running' && j.parts.length > 0, undo: from ? [...from.undo, from] : [],
    items: j.parts.map((p, i) => ({ name: p.name, key: p.sha, buffer: files[i], matrix: p.matrix && new Matrix4().set(...p.matrix) })) }, keepView);
  if (keepView) viewer?.fit();  // 向きはそのまま。直して大きくなっても、はみ出さないように
}

async function shape(d) {  // 図面の形を、サーバーに計算してもらう
  if (!d.base && !d.edits.length) { Object.assign(d, { parts: [], items: [], blocks: {}, groups: {}, motion: null, failed: null }); return; }
  const r = await api('solid', { base: d.base, params: d.values, edits: d.edits });
  d.items = await Promise.all(r.parts.map(async (p) => ({ name: p.name, key: p.sha, buffer: await glb(p.sha, 'api/solid/' + p.sha + '.glb'), matrix: p.matrix && new Matrix4().set(...p.matrix) })));
  d.parts = r.parts;
  d.blocks = r.blocks;
  d.groups = r.groups;
  d.motion = r.motion;
  d.failed = r.failed;
}

// 先に見せた形を、裏で正しい計算に差し替える。続けて命令が来たら、最後の図面だけを頼む。設計を開いたときも、次の命令を待たせないようにここで準備する。
let confirming = false;
async function confirm() {
  if (confirming) return;
  confirming = true;
  while (made?.guessed) {
    const d = made, now = { ...d };
    let error = '';
    try { await shape(now); } catch (e) { error = e.message; }
    if (error) {
      if (made !== d) continue;
      if (changed(d)) cad.say('形を確かめられません: ' + error + '（次の操作でもう一度試します）', 'rkBad');
      break;
    }
    const back = now.failed && [...d.undo].reverse().find((u) => u.edits.length <= now.failed.index && !u.failed);
    if (!back) Object.assign(d, { parts: now.parts, items: now.items, blocks: now.blocks, groups: now.groups, motion: now.motion, failed: now.failed, guessed: false });
    if (made !== d) continue;
    if (back) {  // 当てられない命令があった。その手前まで戻す
      cad.stop();
      cad.say(now.failed.error + (d.edits.length - back.edits.length > 1 ? '（この命令から後の ' + (d.edits.length - back.edits.length) + ' 個を取り消しました）' : ''), 'rkBad');
      setSheet({ ...back, redo: [] }, back.parts.length > 0);
      aim();
      continue;
    }
    viewer?.show(tinted(d), true);
    renderSheet();
  }
  confirming = false;
}

let waiting = 0;  // 待たせている計算。短ければ何も出さない
function working(text) {
  clearTimeout(waiting);
  $('working').hidden = true;
  if (text) waiting = setTimeout(() => { $('workingText').textContent = text; $('working').hidden = false; }, 400);
}

// 図面を変える。make(図面) が、変える項目を返す。append: 最後に足した編集がだめなら、無かったことにする。{ ok, error }
let changing = Promise.resolve();
function change(make, append) {
  return changing = changing.then(async () => {
    const from = made;
    if (!from || from.status === 'running') return { ok: false, error: 'AI が作っている間は変えられません' };
    if (append && from.failed) return { ok: false, error: '編集 ' + (from.failed.index + 1) + ' を当てられないままです。先に、インスペクターの履歴で直すか、元に戻してください' };
    const next = { ...from, ...make(from), undo: [...from.undo, from].slice(-100), redo: [], checks: [], unchecked: [], guessed: false };
    const quick = append && viewer && guess(next, next.edits.at(-1), { materials: catalog.materials, file: (sha) => glbs.get(sha) });
    if (quick) {
      setSheet({ ...next, ...quick, guessed: true }, from.parts.length > 0);
      aim();
      return { ok: true };
    }
    working(append ? '計算しています…' : '変えた値を反映しています…');
    try { await shape(next); } catch (e) { return { ok: false, error: e.message }; } finally { working(''); }
    if (made !== from) return { ok: false, error: '図面が替わったので、やめました' };
    if (append && next.failed?.index === next.edits.length - 1) return { ok: false, error: next.failed.error };
    if (next.failed) cad.say('編集 ' + (next.failed.index + 1) + ' から先を当てられません: ' + next.failed.error + '（履歴で直すか、元に戻してください）', 'rkBad');
    setSheet(next, from.parts.length > 0);
    aim();
    return { ok: true };
  });
}

function travel(back) {  // 元に戻す、やり直す
  const to = (back ? made?.undo : made?.redo)?.at(-1);
  if (!to || made.status === 'running') return;
  const now = made;
  setSheet({ ...to, home: now.file?.name || now.home || to.home, redo: back ? [...now.redo, now] : now.redo.slice(0, -1) }, to.parts.length > 0);
  aim();
}

async function toSolid() {  // 寸法で作る部品を、図面に置く
  const spec = structuredClone(specOf(draft)), title = partOf(draft.part).title, name = draft.part + '1';
  chat.left();
  setSheet(sheet({ title }), true);
  const r = await change(() => ({ edits: [{ op: 'insert', name, at: [0, 0, 0], spec }] }), true);
  if (!r.ok) cad.say(r.error, 'rkBad');
  showTab('Editor');
}

function setDraft(next, keepView) {
  draft = next;
  build = made = null;
  cad?.stop();
  chat.left();
  chat.adopt(null);
  $('cadRibbon').hidden = $('cadLine').hidden = true;
  cad?.changed();
  renderPalette();
  renderInspector();
  renderLists();
  renderBuild();
  renderHead();
  return rebuild(keepView);
}

async function newDesign(id, given) {  // given = 依頼から読み取った { material, params }
  if (!given && made && made.status !== 'running') { cad.run('PART', partOf(id)); return; }  // 図面を開いているなら、そこに置く
  if (busy || !given && !await mayLeave()) return;
  const part = partOf(id);
  let n = 1;
  while (designs.some((d) => d.name === id + n)) n++;
  showTab('Editor');
  const built = setDraft({ name: id + n, base: 0, shown: 0, versions: [], part: id, material: given?.material || part.material,
    params: { ...Object.fromEntries(part.params.map((p) => [p.key, p.default])), ...given?.params } });
  setHash();
  await built;
}

async function openDesign(name, version, force) {
  if (busy && !force || !force && !await mayLeave()) return;
  try {
    const d = await api('designs/' + encodeURIComponent(name));
    const v = version || d.versions.length;
    const at = 'designs/' + encodeURIComponent(name) + '/v' + v;
    const b = await api(at);
    const { spec } = b;
    if (spec.part === 'ai') {
      const files = await Promise.all(b.parts.map((p, i) => glb(p.sha, 'api/' + at + '/part' + (i ? i + 1 : '') + '.glb')));
      const keep = !!made && (made.file?.name || made.home) === name, undo = keep && force ? made.undo : [];
      past = d;
      cad?.stop();
      chat.left();
      setSheet({ ...sheet({ title: b.title, base: { design: name, version: v }, material: spec.material, parts: b.parts, blocks: b.blocks || {}, groups: b.groups || {}, unchecked: b.unchecked, checks: b.checks, edits: b.edits, titles: b.titles, motion: b.motion || null, home: name,
        params: Object.entries(spec.params).map(([n, value]) => ({ name: n, title: b.labels?.[n] || '', value, source: b.sources[n] })), file: { name, shown: v } }), undo,
      items: b.parts.map((p, i) => ({ name: p.name || name, key: p.sha, buffer: files[i], matrix: new Matrix4().makeTranslation(...p.origin) })), guessed: true }, keep);
      aim();
      return;
    }
    past = d;
    const keep = !!draft && draft.name === name;
    const built = setDraft({ name, base: d.versions.length, shown: v, versions: d.versions, saved: structuredClone(spec), ...structuredClone(spec) }, keep);
    setHash();
    await built;
  } catch (e) { say(name + ' を開けません: ' + e.message, true); }
}

async function save() {
  if ($('save').disabled) return;
  if (made) { if (!cad.busy()) await saveMade(made); return; }
  busy = true;
  renderHead();
  const name = draft.base ? draft.name : $('name').value.trim();
  const note = draft.shown && !dirty() ? 'v' + draft.shown + ' に戻した' : '';
  try {
    const d = await api('designs/' + encodeURIComponent(name) + '/versions', { base: draft.base, key: build.key, note });
    say(name + ' を v' + d.versions.length + ' として保存しました');
    await loadDesigns();
    await openDesign(name, d.versions.length, true);
  } catch (e) { say('保存できません: ' + e.message, true); }
  busy = false;
  renderHead();
}

// AI の部品を保存する。依頼の結果なら新しい版、古い版を開いていれば、それを最新の版として積み直す。
async function saveMade(m) {
  if (busy) return;
  let name = m.file?.name || m.home;
  const hand = !m.base || changed(m);
  const base = name ? designs.find((d) => d.name === name)?.latest || 0 : 0;
  if (!name) {
    const root = (m.parts.length > 6 ? 'design' : m.parts[0].name).toLowerCase().replace(/[^a-z0-9_-]/g, '').replace(/^[_-]+/, '').replace(/\d+$/, '').slice(0, 28) || 'design';
    let n = 1;
    while (designs.some((d) => d.name === root + n)) n++;
    name = (await uiPrompt('設計の名前を付けてください。\n英小文字・数字・_・- で 32 文字まで。後から変えられません。', root + n, { title: '「' + m.title + '」を保存', ok: '保存' }))?.trim();
    if (!name) return;
  }
  busy = true;
  renderHead();
  say('保存しています…');
  try {
    const d = await api('designs/' + encodeURIComponent(name) + '/versions', hand ? { base, title: m.title, solid: { base: m.base, params: m.values, edits: m.edits } } : m.file ? { base, restore: m.file.shown } : { base, ai: m.id });
    say(name + ' を v' + d.versions.length + ' として保存しました');
    if (!hand && !m.file) await chat.refresh(m.id);
    await loadDesigns();
    if (made && !made.home) made.home = name;
    await openDesign(name, d.versions.length, true);
  } catch (e) { say('保存できません: ' + e.message, true); }
  busy = false;
  renderHead();
}

async function loadDesigns() {
  designs = (await api('designs')).designs;
  renderLists();
}

// ---- Charon Core -----------------------------------------------------------
async function poll() {
  try {
    const s = await api('status');
    core = s.core;
    catalog.kernelReady = s.kernelReady;
    $('link').textContent = core.online ? 'Core ' + core.version + ' に接続中・シーン ' + (core.scene || '（無題）') +
      (core.mode === 'editor' ? '' : '・シミュレート中（配置にはエディタへの切り替えが必要）') : core.error;
  } catch (e) {
    core = { online: false, url: core.url };
    $('link').textContent = e.message;
  }
  $('vhRocky').classList.toggle('on', core.online);
  $('coreInfo').textContent = $('link').textContent;
  renderHead();
}

async function place() {
  const target = saved(), many = target.parts > 1;
  $('placeText').textContent = target.name + ' v' + target.version + ' を、Core で開いているシーン「' + (core.scene || '無題') + '」に置きます。' + (many ? '部品 ' + target.parts + ' 個を、設計どおりの並びで置きます。' : '');
  const boxes = request?.boxes || [];
  $('replaceRow').hidden = !boxes.length;
  $('replaceText').textContent = '仮の箱「' + boxes.join('」「') + '」と入れ替える' + (many ? '（部品が複数ある設計ではできません）' : core.replace ? '' : '（この Core は対応していません）');
  $('preplace').disabled = many || !core.replace;
  $('preplace').checked = boxes.length > 0 && !many && !!core.replace;
  $('pfixed').checked = many;  // 動く物にすると、はまり合う部品どうしが弾き合う
  $('pmoveRow').hidden = !made?.motion;
  $('pmove').checked = !!made?.motion;
  $('preplace').onchange = $('pmove').onchange = () => {
    for (const id of ['px', 'py', 'pz', 'pfixed']) $(id).disabled = $('preplace').checked || id === 'pfixed' && $('pmove').checked;
    $('manyHint').hidden = !many || $('pmove').checked;
  };
  $('preplace').onchange();
  const dialog = $('placeDialog');
  dialog.returnValue = '';
  dialog.showModal();
  await new Promise((done) => dialog.addEventListener('close', done, { once: true }));
  if (dialog.returnValue !== 'ok') return;
  if ($('preplace').checked) {
    if (await send(target, 'place', { replace: boxes }, (r) => 'Core の仮の箱 ' + r.name + ' を部品に入れ替えました（Core での保存はまだです）' + warned(r))) closeRequest();
    return;
  }
  await send(target, 'place', { position: ['px', 'py', 'pz'].map((id) => $(id).valueAsNumber), fixed: $('pfixed').checked, move: $('pmove').checked },
    (r) => 'Core のシーンに ' + (target.parts > 3 ? target.name + ' v' + target.version + ' の部品 ' + target.parts + ' 個' : r.name) + ' を配置しました（Core での保存はまだです）' + (r.machine ? '。動く機械です。Core でシミュレートを始めると動きます。速さは「🎛 制御盤」で変えられます' : '') + warned(r));
}

const warned = (r) => r.warnings.length ? '。警告: ' + r.warnings.join(' / ') : '';

function closeRequest() {
  request = null;
  renderRequest();
  setHash();
}

async function send(target, action, body, done) {
  busy = true;
  renderHead();
  say('Core へ送っています…');
  let ok = false;
  try { say(done(await api('designs/' + encodeURIComponent(target.name) + '/v' + target.version + '/' + action, body))); ok = true; }
  catch (e) { say(e.message, true); }
  busy = false;
  renderHead();
  return ok;
}

// ---- ブロック ---------------------------------------------------------------
// 下の欄。この図面のブロック（rocky/solid.py の block）と、標準部品の一覧。押すと、図面に置く。
let palette = 'blocks';
const asking = new WeakMap();   // ブロックの一覧 → 形を取りに行っている約束
const pictures = new Map();     // 形の印 → 小さな絵

function openPalette(name) {
  palette = name;
  $('assets').classList.remove('collapsed');
  renderPalette();
}

// ブロックの中の部品（Viewer.show と同じ書き方）。保存した設計や AI の結果には形が付いていないので、図面を作り直してもらう。
async function blockShapes(name) {
  const { blocks, base, values, edits } = made;
  if (!blocks[name].shapes) {
    if (!asking.has(blocks)) asking.set(blocks, api('solid', { base, params: values, edits }).then((r) => { for (const n in blocks) blocks[n].shapes = r.blocks[n]?.shapes; }).finally(() => asking.delete(blocks)));
    await asking.get(blocks);
  }
  if (!blocks[name].shapes) throw new Error('ブロック ' + name + ' の形を読めません');
  return Promise.all(blocks[name].shapes.map(async (s) => s.item || { key: s.sha, buffer: await glb(s.sha, 'api/solid/' + s.sha + '.glb'), matrix: s.matrix && new Matrix4().set(...s.matrix) }));
}

async function picture(name, ico) {
  const blocks = made.blocks;
  try {
    const items = await blockShapes(name), key = items.map((s) => s.key + (s.matrix?.elements.join() || '')).join();
    if (!pictures.has(key)) pictures.set(key, thumbnail(items));
    ico.replaceChildren(el('img', { src: pictures.get(key), alt: '' }));
  } catch (e) { ico.title = e.message; }  // 絵が無くても、置くことはできる
}

function renderPalette() {
  const q = $('asSearch').value.trim().toLowerCase(), names = Object.keys(made?.blocks || {}), drawing = !!made && made.status !== 'running';
  for (const b of document.querySelectorAll('#assets [data-palette]')) b.setAttribute('aria-pressed', b.dataset.palette === palette);
  $('blockCount').textContent = names.length ? '（' + names.length + '）' : '';
  $('makeBlock').disabled = !drawing || !made.parts.length;
  const tile = (ico, name, note, title, run) => {
    const t = el('div', { className: 'asItem', tabIndex: 0, role: 'button', title, onclick: run, onkeydown: (e) => { if (e.key === 'Enter') { e.preventDefault(); run(); } } },
      ico, el('span', { className: 'name', textContent: name }), el('span', { className: 'kind', textContent: note }));
    return t;
  };
  let out;
  if (palette === 'blocks') {
    out = names.filter((n) => n.toLowerCase().includes(q)).map((n) => {
      const ico = el('span', { className: 'ico', textContent: '🧩' }), count = Object.values(made.groups).filter((g) => g.block === n).length, { parts } = made.blocks[n];
      if (viewer && drawing) picture(n, ico);
      return tile(ico, n, '部品 ' + parts.length + '・配置 ' + count, n + '（押して、置く点を指す）\n中の部品: ' + parts.slice(0, 12).join('、') + (parts.length > 12 ? ' …' : ''), () => { if (drawing) cad.run('INSERT', n); });
    });
    if (!out.length) out = [el('div', { className: 'asEmpty', textContent: names.length ? '見つかりません' : 'この図面には、まだブロックがありません。部品をいくつか選んで「🧩 ブロック化」を押すと、ここに入り、同じ物をいくつでも置けます。' })];
  } else {
    out = catalog.parts.filter((p) => (p.title + p.id + (p.note || '')).toLowerCase().includes(q)).sort((a, b) => (b.group === 'standard') - (a.group === 'standard'))
      .map((p) => tile(el('span', { className: 'ico', textContent: p.icon }), p.title, p.group === 'standard' ? '規格の寸法' : '寸法を変えられる', p.title + '（押して、置く点を指す）' + (p.note ? '\n' + p.note : ''), () => newDesign(p.id)));
    if (!out.length) out = [el('div', { className: 'asEmpty', textContent: '見つかりません' })];
  }
  $('assetList').replaceChildren(...out);
}

// ---- 操作 -------------------------------------------------------------------
function splitter(handle, property, min, max, fromRight) {
  const key = 'rocky.' + property;
  const set = (v) => document.documentElement.style.setProperty(property, v + 'px');
  const saved = Number(localStorage.getItem(key));
  if (saved >= min && saved <= max) set(saved);
  handle.onpointerdown = (e) => {
    handle.setPointerCapture(e.pointerId);
    handle.classList.add('dragging');
    handle.onpointermove = (m) => {
      const v = Math.min(max, Math.max(min, fromRight ? innerWidth - m.clientX : m.clientX));
      set(v);
      localStorage.setItem(key, v);
    };
    handle.onpointerup = handle.onpointercancel = () => { handle.onpointermove = null; handle.classList.remove('dragging'); };
  };
}

// ---- AI との接続 --------------------------------------------------------------
function renderLlm(s, text, bad) {
  chat.settings(s);
  $('llmUrl').value = s.url;
  $('llmModel').value = s.model;
  $('llmKey').value = '';
  $('llmKey').placeholder = { saved: '保存済み', config: 'config の物を使用中', env: '環境変数を使用中', none: s.local ? '無くてもよい' : '未設定' }[s.key];
  $('llmForget').hidden = !s.stored;
  const unused = s.stored && s.key !== 'saved' ? '保存した API キーは別の接続先の物なので、使っていません。' : '';
  $('llmInfo').textContent = text || unused + (!s.model ? 'モデル名を入れてください。' : s.key === 'none' && !s.local ? 'API キーを入れてください。' : '設定済みです。');
  $('llmInfo').classList.toggle('warn', !!bad);
}

async function saveLlm(check, key = $('llmKey').value.trim() || undefined) {
  const buttons = ['llmSave', 'llmCheck', 'llmForget'].map($);
  for (const b of buttons) b.disabled = true;
  try {
    const s = await api('llm', { url: $('llmUrl').value, model: $('llmModel').value, key });
    renderLlm(s, check ? '確かめています…' : key === '' ? '保存した API キーを消しました。' : '');
    if (!check) return;
    const r = await api('llm/check', {});
    $('llmModels').replaceChildren(...r.models.map((m) => el('option', { value: m })));
    renderLlm(s, r.seconds === null ? '接続できました。モデルを ' + r.models.length + ' 個から選んでください。' : 'つながりました（' + r.seconds + ' 秒）。');
  } catch (e) {
    $('llmInfo').textContent = e.message;
    $('llmInfo').classList.add('warn');
  } finally {
    for (const b of buttons) b.disabled = false;
  }
}

const toggleSidebar = () => $('sidebar').classList.toggle('hidden');
function toggleAi() {
  const open = $('aiSidebar').hidden;
  $('aiSidebar').hidden = $('aiResize').hidden = !open;
  $('vhAi').classList.toggle('on', open);
}

// STEP を読む。{ names, files, ways }（solid.py の import 命令の中身）
async function importStep(file) {
  const url = await new Promise((done, bad) => { const r = new FileReader(); r.onload = () => done(r.result); r.onerror = () => bad(new Error('「' + file.name + '」を読めません')); r.readAsDataURL(file); });
  return api('import', { data: url.slice(url.indexOf(',') + 1) });
}

async function takeStep(file) {
  if (made?.status === 'running') { cad.say('AI が作っている間は取り込めません', 'rkBad'); return; }
  if (!made) { if (busy || !await mayLeave()) return; freshSheet(); }
  cad.run('IMPORT', file);
}

function bind() {
  for (const b of document.querySelectorAll('.sbTab')) b.onclick = () => showTab(b.dataset.tab);
  $('vhSidebar').onclick = toggleSidebar;
  $('vhAi').onclick = $('aiClose').onclick = toggleAi;
  $('vhRocky').onclick = () => {
    if (core.online) window.open(core.page, 'charonCore');
    else uiAlert(core.error + '\n接続先: ' + core.url + '（⚙ 設定で変えられます）');
  };
  splitter($('sbResize'), '--sb-width', 200, 520, false);
  splitter($('aiResize'), '--ai-width', 260, 640, true);
  $('designFilter').oninput = renderLists;
  $('asSearch').oninput = renderPalette;
  for (const b of document.querySelectorAll('#assets [data-palette]')) b.onclick = () => openPalette(b.dataset.palette);
  $('makeBlock').onclick = () => cad.run('BLOCK');
  $('name').oninput = () => { draft.name = $('name').value.trim(); renderHead(); };
  $('material').onchange = () => { draft.material = $('material').value; build = null; renderHead(); rebuild(true); };
  $('aiPick').onclick = () => { if (made && made.parts.length && made.status !== 'running') cad.run('ASK'); else $('aiError').textContent = '指せる部品が、まだ図面にありません'; };
  $('stepFile').onchange = () => { const [file] = $('stepFile').files; $('stepFile').value = ''; if (file) takeStep(file); };
  addEventListener('dragover', (e) => { if (e.dataTransfer.types.includes('Files')) e.preventDefault(); });
  addEventListener('drop', (e) => {  // 3D に落とした物。外すと、ブラウザがファイルを開いて図面が消えるので、どこに落としても受ける
    const files = [...e.dataTransfer.files];
    if (!files.length || e.defaultPrevented) return;
    e.preventDefault();
    if (!cad || $('photoDialog').open || uiDialogOpen()) return;
    const step = files.find((f) => /\.(step|stp)$/i.test(f.name));
    if (step) takeStep(step); else if (files.some((f) => f.type.startsWith('image/'))) { if ($('aiSidebar').hidden) toggleAi(); chat.addPhotos(files.filter((f) => f.type.startsWith('image/'))); } else cad.say('取り込めるのは、STEP（.step / .stp）と、AI に見せる写真です', 'rkBad');
  });
  $('requestClose').onclick = closeRequest;
  $('newDoc').onclick = newSheet;
  $('toSolid').onclick = toSolid;
  $('docTitle').onchange = () => { const title = $('docTitle').value.trim(); if (!title || !made) { $('docTitle').value = made?.title || ''; return; } made = { ...made, title }; aim(); renderHead(); };
  document.querySelector('#assets .asHead').onclick = () => $('assets').classList.toggle('collapsed');
  $('save').onclick = save;
  $('place').onclick = place;
  $('step').onclick = () => { const s = saved(); location.href = 'api/designs/' + encodeURIComponent(s.name) + '/v' + s.version + (s.parts > 1 ? '/steps.zip' : '/part.step'); };
  $('export').onclick = () => send(saved(), 'export', { move: !!made?.motion }, (r) => (r.note ? r.note + '。' : r.moves ? '動く機械のシーンです。Core で開いてシミュレートを始めると動きます。' : '') + (r.created
    ? 'Core のアセットにシーン ' + r.scene + ' を置きました。Core の Assets から開けます' : 'シーン ' + r.scene + ' は、もう Core にあります'));
  $('coreSave').onclick = async () => {
    try { $('coreUrl').value = (await api('settings', { coreUrl: $('coreUrl').value })).coreUrl; await poll(); }
    catch (e) { $('coreInfo').textContent = e.message; }
  };
  $('llmSave').onclick = () => saveLlm(false);
  $('llmCheck').onclick = () => saveLlm(true);
  $('llmForget').onclick = () => saveLlm(false, '');
  $('showSize').onchange = renderBuild;
  if (viewer) {
    $('fit').onclick = () => viewer.fit();
    for (const b of document.querySelectorAll('[data-view]')) b.onclick = () => viewer.look(b.dataset.view);
    $('showGrid').onchange = () => { viewer.showGrid = $('showGrid').checked; viewer.apply(); };
  }
  addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); save(); return; }
    if (e.ctrlKey || e.metaKey || e.altKey || $('placeDialog').open || $('photoDialog').open || uiDialogOpen()) return;
    const free = e.target === document.body || e.target === $('view');  // 欄やボタンの上では普通の Tab
    if (free && e.key === 'Tab' && !e.shiftKey) { e.preventDefault(); toggleSidebar(); }
    if (free && !made && e.key.toLowerCase() === 'f') viewer?.fit();  // 図面では F はフィレット
  });
  addEventListener('beforeunload', (e) => { if (dirty()) e.preventDefault(); });
  addEventListener('hashchange', openHash);
}

// Core の「⚙ Rocky」から #design=<名前>&v=<版>、「⚙ Rocky で作る」から
// #request=<作ってほしい物>&box=<仮の箱の名前> で開かれる。
async function openHash() {
  const q = new URLSearchParams(location.hash.slice(1));
  const text = (q.get('request') || '').trim();
  if (busy || (text || q.get('design')) && !await mayLeave()) { setHash(); return; }
  if (text) {
    request = { text, boxes: q.getAll('box').filter(Boolean) };
    let hint = {};
    try { hint = await api('suggest', { text }); }
    catch (e) { hint = { notes: [e.message] }; }
    request = { ...request, read: hint.read, assumed: hint.assumed, notes: hint.notes };
    renderRequest();
    showTab('Editor');
    if (!q.get('design')) {
      if (hint.part) await newDesign(hint.part, hint);
      else if (!$('aiPrompt').value) {  // 送るのは利用者。費用がかかるので、勝手には送らない
        $('aiPrompt').value = text.slice(0, 4000);
        if ($('aiSidebar').hidden) toggleAi();
        chat.fresh();
        request.notes = [...(request.notes || []), '依頼の文を AI 欄に入れました。寸法を足して送信すると、AI が作ります'];
        renderRequest();
      }
      return;
    }
  }
  if (q.get('design')) await openDesign(q.get('design'), Number(q.get('v')) || undefined, true);
}

async function main() {
  $('stage').append(el('div', { id: 'sizeLabel', hidden: true }));
  catalog = await api('catalog');
  $('appVer').textContent = 'Version ' + catalog.version;
  $('versions').textContent = ['Charon Rocky ' + catalog.version, ...Object.entries(catalog.versions).map(([k, v]) => k + ' ' + v)].join('\n');
  $('versions').style.whiteSpace = 'pre-line';
  $('material').replaceChildren(...catalog.materials.map((m) => el('option', { value: m.id, textContent: m.title })));
  try { viewer = new Viewer($('view')); }
  catch (e) { console.error(e); fail('このブラウザでは 3D 表示を使えません（WebGL が必要です）'); }
  const marks = viewer && startMarks({ $, el, viewer });
  chat = startChat({ $, el, api, mayLeave, glb, solid: () => ({ base: made.base, params: made.values, edits: made.edits }),
    askPhoto: (file) => askPhoto($, file),
    onPins: (list, signs) => { viewer?.pin(list); marks?.set('pinMark', list.map((p, i) => ({ text: signs[i], part: p.part, at: p.at, title: 'AI に頼む所' }))); },
    onSend: (j) => { if (draft) setSheet(sheet({})); sent = { id: j.id, from: made.parts.length ? made : null }; }, onShape: showJob, onSave: (j) => saveMade(jobSheet(j)),
    onUpdate: (j) => { if (made?.base?.job === j.id && !changed(made)) { made = { ...made, ...jobSheet(j), undo: made.undo, items: made.items }; renderSheet(); } } });
  if (viewer) {
    const clashes = async (values) => (await api('solid/clashes', { base: made.base, params: { ...made.values, ...values }, edits: made.edits })).clashes;
    const bom = startBom({ $, el, viewer, marks, doc: () => made?.status === 'running' ? null : made, materials: () => catalog.materials, select: (names) => cad.select(names), selected: () => cad?.chosen() || new Set() });
    const motion = startMotion({ $, el, viewer, doc: () => made, change, clashes, say: (...a) => cad.say(...a) });
    const view = startLook({ $, viewer, bom, motion });
    cad = startCad({ $, el, viewer, doc: () => made, change, materials: () => catalog.materials,
      clashes,
      act: { importStep, openStep: () => $('stepFile').click(), pin: (s) => { if (chat.pin(s) < 0) cad.say('指せるのは 12 か所までです', 'rkBad'); }, askAi: (write) => { if ($('aiSidebar').hidden) toggleAi(); if (write) $('aiPrompt').focus(); },
        undo: () => travel(true), redo: () => travel(false), fresh: newSheet, save, look: (name) => viewer.look(name), view, block: blockShapes, palette: openPalette, blocked: () => $('placeDialog').open || $('photoDialog').open || uiDialogOpen(),
        param: (part, key) => partOf(part)?.params.find((p) => p.key === key) } });
  }
  bind();
  renderPalette();
  renderInspector();
  renderHead();
  await Promise.all([loadDesigns(), poll(), api('llm').then((s) => renderLlm(s)), chat.load().then((any) => { if (any) toggleAi(); })]);
  $('coreUrl').value = core.url || '';
  setInterval(() => { if (!document.hidden) poll(); }, 3000);
  await openHash();
  if (!draft && !made && (request || !await chat.resume())) freshSheet();
  cad?.begin();
}

main().catch((e) => { console.error(e); $('link').textContent = e.message; });
