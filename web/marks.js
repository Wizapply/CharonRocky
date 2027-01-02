// 3D の上に重ねる番号札。部品に付いて動く。AI に指した所（①）と、部品表の番号に使う。
export function startMarks({ $, el, viewer }) {
  const groups = new Map();  // 組の名前 → [{ part, at, node }]
  const box = $('marks');

  // items は { text, part, at（部品の座標の Vector3）, title, onclick }
  function set(name, items) {
    for (const old of groups.get(name) || []) old.node.remove();
    groups.set(name, items.map((i) => {
      const node = el('button', { type: 'button', className: 'mark ' + name, textContent: i.text, title: i.title || '', onclick: i.onclick || null, tabIndex: -1 });
      box.append(node);
      return { ...i, node };
    }));
    draw();
  }

  function draw() {
    const { clientWidth: w, clientHeight: h } = viewer.canvas;
    for (const m of [...groups.values()].flat()) {
      const p = viewer.parts.get(m.part), [x, y, z] = p ? viewer.screen(m.at.clone().applyMatrix4(p.mesh.matrix)) : [0, 0, 2];
      m.node.hidden = !p || p.state === 2 || z > 1 || x < 0 || y < 0 || x > w || y > h;
      if (!m.node.hidden) m.node.style.transform = 'translate(' + x.toFixed(1) + 'px,' + y.toFixed(1) + 'px) translate(-50%,-50%)';
    }
  }
  viewer.onMarks = draw;
  return { set };
}
