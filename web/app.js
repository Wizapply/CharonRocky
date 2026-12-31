// Charon Rocky の画面。設計の正本はサーバーが持ち、ここは「今いじっている下書き」だけを持つ。
import { Viewer } from './viewer.js';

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

const partOf = (id) => catalog.parts.find((p) => p.id === id);
const specOf = (d) => ({ part: d.part, material: d.material, params: d.params });
const same = (a, b) => a.part === b.part && a.material === b.material &&
  Object.keys(a.params).every((k) => a.params[k] === b.params[k]);
const dirty = () => !!draft && !(draft.shown && draft.saved && same(draft, draft.saved));

// ---- 表示 -----------------------------------------------------------------
function showTab(name) {
  for (const b of document.querySelectorAll('.sbTab')) b.classList.toggle('active', b.dataset.tab === name);
  for (const n of ['Scene', 'Editor', 'Physics']) $('pane' + n).hidden = n !== name;
}

function row(text, note, selected, run) {
  const e = el('div', { className: 'item' + (selected ? ' sel' : ''), tabIndex: 0, onclick: run },
    el('span', { textContent: text }), el('small', { textContent: note }));
  e.onkeydown = (k) => { if (k.key === 'Enter') run(); };
  return e;
}

function renderLists() {
  const q = $('designFilter').value.trim().toLowerCase();
  const shown = designs.filter((d) => d.name.includes(q));
  $('designCount').textContent = designs.length || '';
  $('designList').replaceChildren(...shown.map((d) =>
    row(partOf(d.part)?.icon + ' ' + d.name, 'v' + d.latest, draft && draft.base && draft.name === d.name, () => openDesign(d.name))));
  if (!shown.length) $('designList').append(el('div', { className: 'edHint', textContent: designs.length ? '見つかりません' : 'まだ保存した設計はありません' }));
  $('versionList').replaceChildren(...(draft?.versions || []).slice().reverse().map((v) =>
    row('v' + v.version, new Date(v.created).toLocaleString('ja-JP', { dateStyle: 'short', timeStyle: 'short' }) + (v.note ? '・' + v.note : ''),
      v.version === draft.shown, () => openDesign(draft.name, v.version))));
}

function renderHead() {
  const on = !!draft;
  $('vhTitle').textContent = on ? draft.name : '部品を選んでください';
  $('vhCam').textContent = !on ? '' : !draft.base ? '未保存' : 'v' + draft.shown + (dirty() ? ' から変更あり（未保存）' : '');
  $('save').disabled = busy || !on || !dirty() && draft.shown === draft.base || !build || !build.ok;
  const saved = on && !!draft.shown && !dirty();
  $('step').disabled = !saved;
  $('export').disabled = $('place').disabled = busy || !saved || !core.online;
  $('place').title = !core.online ? 'Charon Core につながっていません' : !saved ? '先に保存してください' : '保存した版を、Core で開いているシーンに置く';
  document.title = (on ? draft.name + (dirty() ? ' *' : '') + ' - ' : '') + 'Charon Rocky';
}

function renderInspector() {
  const on = !!draft;
  $('inspectEmpty').hidden = on;
  for (const id of ['secPart', 'secSize', 'secCheck']) $(id).hidden = !on;
  if (!on) return;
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
  buildTimer = setTimeout(() => rebuild(true), 350);
}

async function rebuild(keepView) {
  clearTimeout(buildTimer);
  const mine = ++building;
  fail('');
  $('loadingText').textContent = catalog.kernelReady ? '形を作っています…' : '形状エンジンを準備しています（初回は少し待ちます）…';
  $('loading').hidden = false;
  try {
    const b = await api('build', specOf(draft));
    const glb = await (await fetch('api/builds/' + b.key + '/part.glb')).arrayBuffer();
    if (mine !== building) return;  // もっと新しい寸法を頼んだ
    catalog.kernelReady = true;
    build = b;
    viewer?.show(glb, keepView);
    if (!b.ok) fail('検査に通っていない項目があります。インスペクターの「検査」を確かめてください');
  } catch (e) {
    if (mine !== building) return;
    build = null;
    fail(e.message);
  }
  $('loading').hidden = true;
  renderBuild();
  renderHead();
}

// ---- 設計 ------------------------------------------------------------------
// 開いている版と Core からの依頼を住所に残す（読み直しても続けられる）。
function setHash() {
  const q = new URLSearchParams();
  if (draft?.shown) { q.set('design', draft.name); q.set('v', draft.shown); }
  if (request) { q.set('request', request.text); for (const b of request.boxes) q.append('box', b); }
  history.replaceState(null, '', q.size ? '#' + q : location.pathname);
}

async function mayLeave() {
  return !dirty() || await uiConfirm('保存していない変更があります。捨てて別の部品を開きますか？');
}

function setDraft(next, keepView) {
  draft = next;
  build = null;
  renderInspector();
  renderLists();
  renderBuild();
  renderHead();
  return rebuild(keepView);
}

async function newDesign(id, given) {  // given = 依頼から読み取った { material, params }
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
    const { spec } = await api('designs/' + encodeURIComponent(name) + '/v' + v);
    const keep = !!draft && draft.name === name;
    const built = setDraft({ name, base: d.versions.length, shown: v, versions: d.versions, saved: structuredClone(spec), ...structuredClone(spec) }, keep);
    setHash();
    await built;
  } catch (e) { say(name + ' を開けません: ' + e.message, true); }
}

async function save() {
  if ($('save').disabled) return;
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
  const target = { name: draft.name, version: draft.shown };
  $('placeText').textContent = target.name + ' v' + target.version + ' を、Core で開いているシーン「' + (core.scene || '無題') + '」に置きます。';
  const boxes = request?.boxes || [];
  $('replaceRow').hidden = !boxes.length;
  $('replaceText').textContent = '仮の箱「' + boxes.join('」「') + '」と入れ替える' + (core.replace ? '' : '（この Core は対応していません）');
  $('preplace').disabled = !core.replace;
  $('preplace').checked = boxes.length > 0 && !!core.replace;
  $('preplace').onchange = () => { for (const id of ['px', 'py', 'pz', 'pfixed']) $(id).disabled = $('preplace').checked; };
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
  await send(target, 'place', { position: ['px', 'py', 'pz'].map((id) => $(id).valueAsNumber), fixed: $('pfixed').checked },
    (r) => 'Core のシーンに ' + r.name + ' を配置しました（Core での保存はまだです）' + warned(r));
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

// ---- Assets -----------------------------------------------------------------
function renderAssets() {
  const q = $('asSearch').value.trim().toLowerCase();
  const out = [];
  for (const [group, title, note, cls] of [['template', '🧱 作成', '寸法を自由に変えられる部品', 'local'], ['standard', '🔩 標準部品', '規格の寸法で作る部品', 'global']]) {
    const hit = catalog.parts.filter((p) => p.group === group && (p.title + p.id + (p.note || '')).toLowerCase().includes(q));
    if (!hit.length) continue;
    out.push(el('div', { className: 'asSec ' + cls }, el('b', { textContent: title }), el('span', { textContent: note })));
    for (const p of hit) {
      const tile = el('div', { className: 'asItem', tabIndex: 0, role: 'button', title: p.title + '（ダブルクリックで作る）' + (p.note ? '\n' + p.note : ''),
        ondblclick: () => newDesign(p.id),
        onclick: () => { for (const o of document.querySelectorAll('.asItem.pick')) o.classList.remove('pick'); tile.classList.add('pick'); },
        onkeydown: (e) => { if (e.key === 'Enter') newDesign(p.id); } },
      el('span', { className: 'ico', textContent: p.icon }), el('span', { className: 'name', textContent: p.title }));
      out.push(tile);
    }
  }
  $('assetList').replaceChildren(...(out.length ? out : [el('div', { className: 'asEmpty', textContent: '見つかりません' })]));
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

const toggleSidebar = () => $('sidebar').classList.toggle('hidden');
function toggleAi() {
  const open = $('aiSidebar').hidden;
  $('aiSidebar').hidden = $('aiResize').hidden = !open;
  $('vhAi').classList.toggle('on', open);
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
  $('asSearch').oninput = renderAssets;
  $('name').oninput = () => { draft.name = $('name').value.trim(); renderHead(); };
  $('material').onchange = () => { draft.material = $('material').value; build = null; renderHead(); rebuild(true); };
  $('requestClose').onclick = closeRequest;
  $('save').onclick = save;
  $('place').onclick = place;
  $('step').onclick = () => { location.href = 'api/designs/' + encodeURIComponent(draft.name) + '/v' + draft.shown + '/part.step'; };
  $('export').onclick = () => send({ name: draft.name, version: draft.shown }, 'export', {}, (r) => r.created
    ? 'Core のアセットにシーン ' + r.scene + ' を置きました。Core の Assets から開けます' : 'シーン ' + r.scene + ' は、もう Core にあります');
  $('coreSave').onclick = async () => {
    try { $('coreUrl').value = (await api('settings', { coreUrl: $('coreUrl').value })).coreUrl; await poll(); }
    catch (e) { $('coreInfo').textContent = e.message; }
  };
  $('showSize').onchange = renderBuild;
  if (viewer) {
    $('fit').onclick = () => viewer.fit();
    for (const b of document.querySelectorAll('[data-view]')) b.onclick = () => viewer.look(b.dataset.view);
    $('edges').onclick = () => { viewer.showEdges = $('edges').classList.toggle('on'); viewer.apply(); };
    $('section').onclick = () => { viewer.cutting = $('section').classList.toggle('on'); $('cut').hidden = !viewer.cutting; viewer.apply(); };
    $('cut').oninput = () => { viewer.cutAt = $('cut').valueAsNumber; viewer.apply(); };
    $('showGrid').onchange = () => { viewer.showGrid = $('showGrid').checked; viewer.apply(); };
  }
  addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); save(); return; }
    if (e.ctrlKey || e.metaKey || e.altKey || $('placeDialog').open || uiDialogOpen()) return;
    const free = e.target === document.body || e.target === $('view');  // 欄やボタンの上では普通の Tab
    if (free && e.key === 'Tab' && !e.shiftKey) { e.preventDefault(); toggleSidebar(); }
    if (free && e.key.toLowerCase() === 'f') viewer?.fit();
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
  bind();
  renderAssets();
  renderInspector();
  renderHead();
  await Promise.all([loadDesigns(), poll()]);
  $('coreUrl').value = core.url || '';
  setInterval(() => { if (!document.hidden) poll(); }, 3000);
  await openHash();
}

main().catch((e) => { console.error(e); $('link').textContent = e.message; });
