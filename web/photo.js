// AI に見せる写真やスケッチ。縮めて JPEG に描き直し（撮った場所などの情報はここで消える）、大きさの基準になる線を引いてもらう。
const MAX = 1600;   // 長い辺の画素
const RED = '#ff3b30';

async function load(file) {
  let image;
  try { image = await createImageBitmap(file); } catch (e) { throw new Error('「' + file.name + '」を読めません。JPEG か PNG の画像を選んでください'); }
  const k = Math.min(1, MAX / Math.max(image.width, image.height)), canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(image.width * k));
  canvas.height = Math.max(1, Math.round(image.height * k));
  const c = canvas.getContext('2d');
  c.fillStyle = '#fff';  // 透明な所
  c.fillRect(0, 0, canvas.width, canvas.height);
  c.drawImage(image, 0, 0, canvas.width, canvas.height);
  return canvas;
}

function line(c, [a, b], k, text) {  // 両端に短い線を付けた寸法線。k は線の太さ
  const d = [b[0] - a[0], b[1] - a[1]], n = Math.hypot(...d) || 1, side = [-d[1] / n * k * 4, d[0] / n * k * 4];
  for (const [color, width] of [['#fff', k * 2.2], [RED, k]]) {
    c.strokeStyle = color;
    c.lineWidth = width;
    c.beginPath();
    for (const [p, q] of [[a, b], ...[a, b].map((p) => [[p[0] - side[0], p[1] - side[1]], [p[0] + side[0], p[1] + side[1]]])]) { c.moveTo(...p); c.lineTo(...q); }
    c.stroke();
  }
  if (!text) return;
  c.font = 'bold ' + k * 7 + 'px sans-serif';
  c.textAlign = 'center';
  c.lineWidth = k * 1.5;
  c.strokeStyle = '#fff';
  c.fillStyle = RED;
  const at = [(a[0] + b[0]) / 2 + side[0] * 2.5, (a[1] + b[1]) / 2 + side[1] * 2.5 + k * 2];
  c.strokeText(text, ...at);
  c.fillText(text, ...at);
}

// 写真を 1 枚受け取り、基準の線を聞く。{ url: 線を描き入れた JPEG, mm（図に書いてある寸法を使うなら 0） } か null（やめた）。読めなければ投げる
export async function askPhoto($, file) {
  const photo = await load(file), dialog = $('photoDialog'), view = $('photoView'), c = view.getContext('2d');
  const k = Math.min(1, 640 / photo.width, innerHeight * 0.55 / photo.height);
  view.width = Math.round(photo.width * k);
  view.height = Math.round(photo.height * k);
  let ends = null, down = false;
  const draw = () => {
    c.drawImage(photo, 0, 0, view.width, view.height);
    if (ends) line(c, ends, 2.5, '');
    const length = ends && Math.hypot(ends[1][0] - ends[0][0], ends[1][1] - ends[0][1]), mm = $('photoMm').valueAsNumber, written = $('photoWritten').checked;
    $('photoMm').disabled = written;
    $('photoOk').disabled = !written && !(length > 12 && mm > 0 && mm < 1e5);
    $('photoHint').textContent = written ? '図に書いてある数を、そのまま寸法にします。' : !(length > 12) ? '写真の上で、長さが分かる所の端から端まで、線を引いてください。' : mm > 0 ? '' : 'その線の長さを入れてください。';
  };
  const at = (e) => { const r = view.getBoundingClientRect(); return [(e.clientX - r.left) * view.width / r.width, (e.clientY - r.top) * view.height / r.height]; };
  view.onpointerdown = (e) => { view.setPointerCapture(e.pointerId); down = true; ends = [at(e), at(e)]; $('photoWritten').checked = false; draw(); };
  view.onpointermove = (e) => { if (down) { ends[1] = at(e); draw(); } };
  view.onpointerup = view.onpointercancel = () => { down = false; if (ends && !$('photoMm').value) $('photoMm').focus(); };
  $('photoMm').value = '';
  $('photoMm').oninput = $('photoWritten').onchange = draw;
  $('photoWritten').checked = false;
  draw();
  dialog.returnValue = '';
  dialog.showModal();
  await new Promise((done) => dialog.addEventListener('close', done, { once: true }));
  if (dialog.returnValue !== 'ok') return null;
  const written = $('photoWritten').checked, mm = written ? 0 : $('photoMm').valueAsNumber;
  if (!written) line(photo.getContext('2d'), ends.map((p) => p.map((v) => v / k)), Math.max(photo.width, photo.height) / 300, mm + ' mm');
  return { url: photo.toDataURL('image/jpeg', 0.86), mm };
}
