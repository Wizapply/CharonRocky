// 3D の見え方（透視と平行、半透明、断面、分解表示）。図面は変えない。
export function startLook({ $, viewer, bom, motion }) {
  const { cut } = viewer, keep = (key, v) => localStorage.setItem('rocky.' + key, v);
  const axes = document.querySelectorAll('#cutBar [data-axis]'), lenses = document.querySelectorAll('[data-lens]');
  let timer = 0, way = 1;

  function lens(name) {
    viewer.setOrtho(name === 'ortho');
    keep('lens', name);
    show();
  }

  function xray(on = !viewer.xray) {
    viewer.xray = on;
    viewer.apply();
  }

  function section(on = !cut.on) {
    if (!on) stop();
    viewer.setCut({ on });
  }

  function place(mm) {
    const [low, high] = viewer.cutRange();
    viewer.setCut({ at: { ...cut.at, [cut.axis]: Math.min(high, Math.max(low, mm)) } });
  }

  function stop() { clearInterval(timer); timer = 0; show(); }

  function play() {  // 端から端まで、行ったり来たりする
    if (timer) { stop(); return; }
    timer = setInterval(() => {
      const [low, high] = viewer.cutRange(), next = viewer.cutAt() + way * (high - low) / 120;
      if (next >= high || next <= low) way = -way;
      if (!document.hidden) place(next);
    }, 50);
    show();
  }

  function show() {  // 表示の状態を、ボタンと目盛りに写す
    const flat = viewer.camera.isOrthographicCamera, [low, high] = viewer.cutRange(), at = viewer.cutAt();
    for (const b of lenses) b.classList.toggle('on', (b.dataset.lens === 'ortho') === !!flat);
    for (const b of axes) b.classList.toggle('on', b.dataset.axis === cut.axis);
    $('edges').classList.toggle('on', viewer.showEdges);
    $('xray').classList.toggle('on', viewer.xray);
    $('clear').hidden = !viewer.xray;
    $('section').classList.toggle('on', cut.on);
    $('cutBar').hidden = !cut.on;
    $('cutFlip').classList.toggle('on', cut.flip);
    $('cutOnly').classList.toggle('on', cut.only);
    $('cutPlay').textContent = timer ? '⏸' : '▶';
    Object.assign($('cut'), { min: low, max: high, step: (high - low) / 1000 || 1 });
    $('cut').value = at;
    if (document.activeElement !== $('cutAt') || timer) $('cutAt').value = +at.toFixed(2);
  }

  for (const b of lenses) b.onclick = () => lens(b.dataset.lens);
  for (const b of axes) b.onclick = () => viewer.setCut({ axis: b.dataset.axis });
  $('edges').onclick = () => { viewer.showEdges = !viewer.showEdges; viewer.apply(); };
  $('xray').onclick = () => xray();
  $('clear').oninput = () => { viewer.opacity = $('clear').valueAsNumber; keep('clear', viewer.opacity); viewer.apply(); };
  $('section').onclick = () => section();
  $('cut').oninput = () => { if (timer) stop(); place($('cut').valueAsNumber); };
  $('cutAt').onchange = () => { if (timer) stop(); if (Number.isFinite($('cutAt').valueAsNumber)) place($('cutAt').valueAsNumber); $('cutAt').value = +viewer.cutAt().toFixed(2); };
  $('cutFlip').onclick = () => viewer.setCut({ flip: !cut.flip });
  $('cutOnly').onclick = () => viewer.setCut({ only: !cut.only });
  $('cutFace').onclick = () => { viewer.lookAtCut(); keep('lens', 'ortho'); show(); };
  $('cutPlay').onclick = play;
  $('view').addEventListener('wheel', (e) => {  // Shift+ホイールで、1 枚ずつめくる
    if (!cut.on || !e.shiftKey) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    if (timer) stop();
    const [low, high] = viewer.cutRange();
    place(viewer.cutAt() + Math.sign(e.deltaY || e.deltaX) * (high - low) / 100);
  }, { capture: true, passive: false });

  const clear = Number(localStorage.getItem('rocky.clear'));
  if (clear >= 0.05 && clear <= 0.8) viewer.opacity = clear;
  $('clear').value = viewer.opacity;
  viewer.onCut = show;
  if (localStorage.getItem('rocky.lens') === 'ortho') viewer.setOrtho(true);
  show();
  return { lens: () => lens(viewer.camera.isOrthographicCamera ? 'perspective' : 'ortho'), xray, section, explode: () => bom.explode(), bom: () => bom.show(),
    still() { bom.still(); motion.still(); }, render() { motion.render(); bom.render(); }, bomRender: bom.render };
}
