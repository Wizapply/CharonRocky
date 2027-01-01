// 右の AI 欄。依頼を送り、進み具合を取りに行き、できた形を 3D に出す。
// AI が書いた文は外から来た物なので、必ず textContent で出す。

const TAGS = { done: '完成', unfinished: '未完成', question: '質問', stopped: '作れません', cancelled: '取り消し', error: 'エラー' };
const EXAMPLES = ['幅80、奥行50、厚さ6 mmのアルミの板。四隅から10 mmの所にφ5の穴を4個。',
  '机の端（厚さ25 mm）に挟んで使う、ヘッドホン用のフック。材質はABS。',
  '車のエンジン。直列4気筒で、中のピストン、クランク軸、カム軸、バルブも作る。'];
const num = (v) => String(+v.toFixed(3));

// api: サーバーを呼ぶ / mayLeave: 保存していない下書きを捨ててよいか / solid: 今の図面を、サーバーへ渡す形で返す
// glb(中身の印, 住所): .glb を取ってくる（同じ物は一度だけ）/ onSend: 送った / onShape: 形を出す / onSave: 保存する
// onUpdate: 出している形の、題名や状態が変わった
export function startChat({ $, el, api, mayLeave, solid, onSend, onShape, onSave, onUpdate, glb }) {
  let jobs = [];
  let after = null;      // 次の依頼を、どれの続きにするか（依頼の番号か、画面の図面 { title }。null なら新しく作る）
  let shown = null;      // 3D に出している依頼
  let follow = false;    // 途中の形を出し続けるか（ほかの部品を開いたらやめる）
  let drawn = '';        // 取りに行った形（依頼の番号 + 形の番号）
  let sending = false;
  const cards = new Map();
  const find = (id) => jobs.find((j) => j.id === id);
  const running = () => jobs.find((j) => j.status === 'running');

  function button(text, title, run) {
    return el('button', { type: 'button', textContent: text, title, onclick: run });
  }

  const line = (label, text, cls) => el('div', { className: cls || '' }, el('b', { textContent: label }), text);

  function card(j) {
    const live = j.status === 'running';
    const box = el('div', { className: 'aiMsg bot rkCard' + (live ? ' live' : j.status === 'done' || j.status === 'question' ? '' : ' fail') });
    if (live) {
      box.append(...j.steps.map((s) => el('div', { className: 'rkStep' + (s.ok ? '' : ' rkWarn'), textContent: (s.ok ? '✓ ' : '↻ ') + s.text })),
        el('div', { className: 'aiDots', textContent: j.phase }), el('span', { className: 'meta', textContent: Math.floor(j.seconds) + ' 秒' }));
      return box;
    }
    box.append(el('div', {}, el('span', { className: 'tag', textContent: TAGS[j.status] || j.status }), el('b', { textContent: j.title })),
      el('div', { textContent: j.message }));
    if (j.parts.length) {
      const many = j.parts.length > 4;  // 部品の多い機械では、長い一覧を下の折りたたみに任せる
      if (!many) for (const p of j.parts) box.append(line(j.parts.length > 1 ? p.name + ': ' : '外形: ', p.size.map((v) => +v.toFixed(2)).join(' × ') + ' mm'));
      const list = (source) => {
        const found = j.params.filter((p) => p.source === source), rest = found.length - 12;
        return found.slice(0, 12).map((p) => (p.title || p.name) + ' ' + num(p.value)).join('、') + (rest > 0 ? ' ほか ' + rest + ' 個' : '');
      };
      if (list('assumed')) box.append(line('AI が決めた寸法: ', list('assumed'), 'rkWarn'));
      if (j.unchecked.length) box.append(line('確かめていない寸法: ', j.unchecked.join('、'), 'rkWarn'));
      if (j.changes.length) {
        box.append(el('b', { textContent: '変わった所' }), el('ul', {}, ...j.changes.slice(0, 12).map((c) =>
          el('li', { textContent: (j.parts.length > 1 ? c.part + ' の ' : '') + c.name + ': ' + c.before + ' → ' + c.after })), ...(j.changes.length > 12 ? [el('li', { textContent: 'ほか ' + (j.changes.length - 12) + ' か所' })] : [])));
      }
      const bad = j.checks.filter((c) => !c.ok);
      if (bad.length) {
        box.append(el('b', { className: 'rkWarn', textContent: '合わない検査' }), el('ul', {}, ...bad.slice(0, 8).map((c) =>
          el('li', { textContent: (many && c.part ? c.part + ' の ' : '') + c.name + ': 期待 ' + c.want + '、実際 ' + c.got }))));
      }
      const show = button('👁 表示', 'この形を 3D に出し、続きの依頼でこれを直す', () => open(j));
      show.dataset.show = j.id;
      const save = button(j.saved ? '✓ ' + j.home + ' v' + j.saved : '💾 保存', j.saved ? 'この形は保存してあります' : j.home ? j.home + ' の新しい版として保存する' : '名前を付けて保存する。保存すると Core へ配置できる', () => onSave(j));
      save.disabled = !!j.saved;
      box.append(el('div', { className: 'rkActions' }, show, ...(j.savable ? [save] : []), ...(many ? [] : j.parts).map((p, i) =>
        el('a', { href: 'api/ai/' + j.id + '/' + j.shape + '/' + i + '.step', textContent: '📐 STEP' + (j.parts.length > 1 ? ' ' + p.name : ''), title: 'ほかの CAD で開けるファイルを保存する' }))));
      box.append(el('details', {}, el('summary', { textContent: '寸法と検査（' + j.checks.filter((c) => c.ok).length + '/' + j.checks.length + ' 合格）' }),
        el('div', { className: 'aiLog', textContent: [...j.params.map((p) => (p.title ? p.title + '（' + p.name + '）' : p.name) + ' = ' + num(p.value) +
          { user: '（依頼）', assumed: '（AI が決めた）', kept: '（前のまま）' }[p.source]), '',
        ...j.checks.map((c) => (c.ok ? '✓ ' : '✗ ') + (c.part ? c.part + ' ' : '') + c.name + ': ' + c.got)].join('\n') })));
    }
    if (j.code) box.append(el('details', {}, el('summary', { textContent: 'コード' }), el('div', { className: 'aiLog', textContent: j.code })));
    box.append(el('span', { className: 'meta', textContent: Math.round(j.seconds) + ' 秒・AI ' + j.calls + ' 回・' + j.tokens.toLocaleString() + ' トークン' }));
    return box;
  }

  function put(j) {  // 変わった 1 件だけを描き直す（ほかの開いた欄を閉じない）
    const chat = $('aiChat');
    const atEnd = chat.scrollHeight - chat.scrollTop - chat.clientHeight < 40;
    const next = card(j);
    const old = cards.get(j.id);
    if (old) old.replaceWith(next);
    else {
      chat.append(el('div', { className: 'aiMsg user', textContent: j.text }, ...(j.editing ? [el('span', { className: 'meta', textContent: '「' + j.editing + '」を直す' })] : [])), next);
    }
    cards.set(j.id, next);
    if (atEnd || !old) chat.scrollTop = chat.scrollHeight;
  }

  function mark() {
    const live = running();
    $('aiWelcome').hidden = jobs.length > 0;
    for (const b of $('aiChat').querySelectorAll('[data-show]')) {
      const on = b.dataset.show === shown;
      b.textContent = on ? '👁 表示中' : '👁 表示';
      b.disabled = on && after === shown || !!live;
    }
    const last = find(after);
    $('aiTarget').textContent = live ? '作っています' : after?.title ? '次の依頼: 「' + after.title + '」を直す'
      : !last ? '次の依頼: 新しく作る'
      : last.parts.length ? '次の依頼: 「' + last.title + '」を直す' : last.status === 'question' ? '次の依頼: 質問への返事'
        : last.status === 'error' || last.status === 'cancelled' ? '次の依頼: やり直し' : '次の依頼: 条件を足してもう一度';
    $('aiNew').disabled = !!live || !after;
    $('aiGo').disabled = !!live || sending;
    $('aiStop').disabled = !live;
    $('vhAi').classList.toggle('busy', !!live);
  }

  async function draw(j, keepView) {  // 形を取ってきて 3D に出す
    const key = j.id + '/' + j.shape;
    if (!j.parts.length || drawn === key) return;
    drawn = key;
    try {
      const files = await Promise.all(j.parts.map((p, i) => glb(p.sha, 'api/ai/' + key + '/' + i + '.glb')));
      if (drawn !== key) return;  // 取っている間に、別の形になった
      const same = shown === j.id;
      shown = j.id;
      onShape(j, files, keepView || same);
    } catch (e) {
      if (drawn === key) drawn = '';  // 途中の形は、取る前に次へ替わることがある。次の回で取り直す
    }
    mark();
  }

  async function open(j) {
    if (!await mayLeave()) return;
    after = j.id;
    await draw(j);
    mark();
  }

  async function watch(id) {
    for (let missed = 0; ;) {
      await new Promise((done) => setTimeout(done, 700));
      let j;
      try { j = await api('ai/' + id); missed = 0; } catch (e) {
        if (++missed < 5) continue;
        j = { ...find(id), status: 'error', message: '途中で Rocky とつながらなくなりました: ' + e.message, title: '', parts: [], params: [], checks: [], changes: [], unchecked: [], code: '', calls: 0, tokens: 0 };
      }
      const before = find(id);
      jobs = jobs.map((o) => o.id === id ? j : o);
      put(j);
      if (follow) await draw(j, !!before?.editing);
      if (shown === id) onUpdate(j);
      if (j.status !== 'running') {
        // 形が無いまま失敗したら、書いた文を戻して、そのまま送り直せるようにする
        if (!j.parts.length && (j.status === 'error' || j.status === 'cancelled') && !$('aiPrompt').value) $('aiPrompt').value = j.text;
        follow = false;
        mark();
        return;
      }
      mark();
    }
  }

  async function send() {
    const text = $('aiPrompt').value.trim();
    if (!text || sending || running()) return;
    sending = true;
    mark();
    try {
      if (!after?.title && !await mayLeave(true)) return;
      const j = await api('ai', after?.title ? { text, solid: solid() } : { text, after });
      jobs.push(j);
      after = j.id;
      $('aiPrompt').value = '';
      $('aiError').textContent = '';
      follow = true;
      onSend(j);
      put(j);
      watch(j.id);
    } catch (e) { $('aiError').textContent = e.message; } finally {
      sending = false;
      mark();
    }
  }

  $('aiGo').onclick = send;
  $('aiStop').onclick = () => { const j = running(); if (j) api('ai/' + j.id + '/stop', {}).catch((e) => { $('aiError').textContent = e.message; }); };
  $('aiNew').onclick = () => { after = null; mark(); $('aiPrompt').focus(); };
  $('aiPrompt').onkeydown = (e) => {
    if (e.isComposing || e.keyCode === 229) return;  // 変換を確定する Enter
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
  };
  $('aiExamples').replaceChildren(...EXAMPLES.map((text) => button(text, 'この例を入力欄に入れる', () => { $('aiPrompt').value = text; $('aiPrompt').focus(); })));

  return {
    async load() {  // 画面を読み直しても、Rocky が動いている間は会話が残る
      jobs = (await api('ai')).jobs;
      jobs.forEach(put);
      after = jobs.at(-1)?.id ?? null;
      const live = running();
      if (live) { follow = true; watch(live.id); }
      mark();
      return jobs.length > 0;
    },
    async resume() {  // 読み直した後、最後の形を出す。無ければ false
      const last = find(after);
      if (last?.parts.length) await draw(last);
      return !!shown;
    },
    adopt(next) { if (running()) return; after = next; mark(); },  // 図面を開いたか、手で直した。次の依頼でそれを直す
    fresh() { after = null; mark(); },
    async refresh(id) {  // 保存した後、カードの表示を合わせる
      const j = await api('ai/' + id);
      jobs = jobs.map((o) => o.id === id ? j : o);
      put(j);
      mark();
    },
    left() { shown = null; drawn = ''; follow = false; mark(); },  // ほかの部品を開いた
    settings(s) {
      const host = s.url.replace(/^https?:\/\//, '').split('/')[0];
      const missing = !s.ready ? 'AI の接続先とモデルを「⚙ 設定」で入れてください' : s.key === 'none' && !s.local ? 'API キーを「⚙ 設定」で入れてください' : '';
      $('aiConf').textContent = missing || s.model + '（' + host + '）へ、書いた文と、作る部品の寸法・コードを送ります' + (s.local ? '' : '。使った分の料金がかかります');
      $('aiConf').classList.toggle('bad', !!missing);
    },
  };
}
