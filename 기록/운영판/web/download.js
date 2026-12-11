/* 기기별 일괄 저장.
   아이폰: 공유 시트의 '이미지 저장'으로 사진 앱에 바로 저장(묶음 단위).
   갤럭시: 파일을 순서대로 내려받아 갤러리(다운로드 앨범)에 저장.
   공통 대안 및 PC: ZIP. */
(function () {
  const ua = navigator.userAgent;
  const isIOS = /iPad|iPhone|iPod/.test(ua) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  const isAndroid = /Android/i.test(ua);
  const inApp = /KAKAOTALK|Instagram|FBAN|FBAV|NAVER\(inapp|Line\/|everytimeApp|DaumApps/i.test(ua);
  const IOS_BATCH = 20, ANDROID_GAP = 500;
  const ZIP_PART = isIOS ? 400 * 1024 * 1024 : isAndroid ? 800 * 1024 * 1024 : 3500 * 1024 * 1024;

  const table = new Uint32Array(256).map((_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
  function crc32(buf) { let c = 0xFFFFFFFF; for (let i = 0; i < buf.length; i++) c = table[(c ^ buf[i]) & 255] ^ (c >>> 8); return (c ^ 0xFFFFFFFF) >>> 0; }

  /* 무압축 ZIP. JPEG는 더 줄어들지 않으므로 압축에 시간을 쓰지 않는다. */
  /* 촬영 일시(예: "2026-10-30 19:29:59")를 ZIP의 날짜 형식으로. 없으면 행사 시작 시각을 쓴다 */
  function dosStamp(taken) {
    const m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})/.exec(taken || '') || [0, 2026, 10, 30, 19, 0, 0];
    const [Y, Mo, D, h, mi, se] = m.slice(1).map(Number);
    return { time: (h << 11) | (mi << 5) | (se >> 1), date: ((Y - 1980) << 9) | (Mo << 5) | D };
  }

  function zipBlob(entries) {
    const enc = new TextEncoder(), parts = [], central = [];
    let offset = 0;
    for (const e of entries) {
      const st = dosStamp(e.taken);
      const name = enc.encode(e.name);
      const h = new DataView(new ArrayBuffer(30));
      h.setUint32(0, 0x04034b50, true); h.setUint16(4, 20, true); h.setUint16(6, 0x0800, true); h.setUint16(8, 0, true);
      h.setUint16(10, st.time, true); h.setUint16(12, st.date, true); h.setUint32(14, e.crc, true); h.setUint32(18, e.size, true);
      h.setUint32(22, e.size, true); h.setUint16(26, name.length, true); h.setUint16(28, 0, true);
      parts.push(h.buffer, name, e.blob);
      const c = new DataView(new ArrayBuffer(46));
      c.setUint32(0, 0x02014b50, true); c.setUint16(4, 20, true); c.setUint16(6, 20, true); c.setUint16(8, 0x0800, true); c.setUint16(10, 0, true);
      c.setUint16(12, st.time, true); c.setUint16(14, st.date, true); c.setUint32(16, e.crc, true); c.setUint32(20, e.size, true); c.setUint32(24, e.size, true);
      c.setUint16(28, name.length, true); c.setUint32(42, offset, true);
      central.push(c.buffer, name);
      offset += 30 + name.length + e.size;
    }
    const cdSize = central.reduce((s, x) => s + x.byteLength, 0);
    const end = new DataView(new ArrayBuffer(22));
    end.setUint32(0, 0x06054b50, true); end.setUint16(8, entries.length, true); end.setUint16(10, entries.length, true);
    end.setUint32(12, cdSize, true); end.setUint32(16, offset, true);
    return new Blob([...parts, ...central, end.buffer], { type: 'application/zip' });
  }

  async function fetchRetry(url, signal) {
    let err;
    for (let i = 0; i < 3; i++) {
      try {
        const r = await fetch(url, { signal });
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return await r.blob();
      } catch (e) { if (e.name === 'AbortError') throw e; err = e; await new Promise(s => setTimeout(s, 700 * (i + 1))); }
    }
    throw err;
  }

  function saveBlob(blob, name) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = name; a.style.display = 'none';
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }

  function splitBySize(items, max) {
    const out = []; let cur = [], s = 0;
    for (const it of items) {
      if (cur.length && s + it.bytes > max) { out.push(cur); cur = []; s = 0; }
      cur.push(it); s += it.bytes;
    }
    if (cur.length) out.push(cur);
    return out;
  }

  /* 파일을 동시에 4개씩 받아 ZIP 항목을 만든다 */
  async function fetchEntries(items, onTick, signal) {
    const res = new Array(items.length); let next = 0, done = 0;
    async function worker() {
      while (next < items.length) {
        const i = next++;
        const blob = await fetchRetry(items[i].url, signal);
        const crc = crc32(new Uint8Array(await blob.arrayBuffer()));
        res[i] = { name: items[i].name, blob, crc, size: blob.size, taken: items[i].taken };
        onTick(++done);
      }
    }
    await Promise.all([worker(), worker(), worker(), worker()]);
    return res;
  }

  async function asFiles(items, onTick, signal) {
    const res = new Array(items.length); let next = 0, done = 0;
    async function worker() {
      while (next < items.length) {
        const i = next++;
        const blob = await fetchRetry(items[i].url, signal);
        res[i] = new File([blob], items[i].name, { type: 'image/jpeg' });
        onTick(++done);
      }
    }
    await Promise.all([worker(), worker(), worker(), worker()]);
    return res;
  }

  function canShareFiles() {
    try {
      return !!(navigator.canShare && navigator.canShare({ files: [new File([new Blob(['x'], { type: 'image/jpeg' })], 'a.jpg', { type: 'image/jpeg' })] }));
    } catch (e) { return false; }
  }

  window.BITSave = { isIOS, isAndroid, inApp, IOS_BATCH, ANDROID_GAP, ZIP_PART, zipBlob, crc32, fetchEntries, asFiles, saveBlob, splitBySize, fetchRetry, canShareFiles };
})();
