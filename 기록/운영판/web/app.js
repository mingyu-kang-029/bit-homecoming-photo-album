(function () {
  const CONTACT = { who: '운영진', phone: '010-0000-0000' }; // 배포 전에 실제 문의처로 바꾼다
  const COHORTS = ['PEB', ...Array.from({ length: 41 }, (_, i) => i + '기'), '교수님', '기타'];
  const PAGE = 60;
  const MAX_ZOOM = 6, TAP_ZOOM = 2.6;
  const app = document.getElementById('app');
  const live = document.getElementById('live');
  const S = window.BITSave;
  const svg = (d, s = 20, w = 2) => `<svg xmlns="http://www.w3.org/2000/svg" width="${s}" height="${s}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${w}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;
  const ic = {
    cal: svg('<path d="M8 2v3"/><path d="M16 2v3"/><rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18"/>', 19),
    pin: svg('<path d="M20 10c0 4.993-5.539 10.193-7.399 11.799a1 1 0 0 1-1.202 0C9.539 20.193 4 14.993 4 10a8 8 0 0 1 16 0"/><circle cx="12" cy="10" r="3"/>', 19),
    img: svg('<rect width="18" height="18" x="3" y="3" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-3.086-3.086a2 2 0 0 0-2.828 0L6 21"/>', 19),
    check: svg('<path d="M20 6 9 17l-5-5"/>', 15, 3),
    back: svg('<path d="m15 18-6-6 6-6"/>'),
    left: svg('<path d="m15 18-6-6 6-6"/>'),
    right: svg('<path d="m9 18 6-6-6-6"/>'),
  };
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const fmtSize = b => b >= 1e9 ? (b / 1e9).toFixed(1) + 'GB' : Math.max(1, Math.round(b / 1e6)) + 'MB';
  const say = t => { live.textContent = t; };
  const store = (area, key, val) => { try { window[area].setItem(key, JSON.stringify(val)); } catch (e) {} };
  const recall = (area, key) => { try { return JSON.parse(window[area].getItem(key) || 'null'); } catch (e) { return null; } };

  let site = null, photos = [], byId = new Map(), numberOf = new Map();
  /* 체크는 화면과 상관없이 하나로 유지한다. 크게 보기, 내 사진, 전체 사진을 오가도, 새로고침해도 풀리지 않는다. */
  const selected = new Set(recall('sessionStorage', 'selected') || []);
  const saveSelection = () => store('sessionStorage', 'selected', [...selected]);
  const view = { list: [], ctx: 'all', ensure: null };
  let observer = null;

  const url = (kind, id) => `${site.assetBase || ''}photos/${kind}/${id}.jpg`;
  async function j(path) {
    const r = await fetch(path, { cache: 'no-cache' });
    if (r.status === 401) { location.reload(); throw new Error('로그인 만료'); }
    if (!r.ok) throw new Error(r.status);
    return r.json();
  }
  const cleanName = s => (s || '').normalize('NFC').replace(/\s+/g, '');
  // 기수·이름은 다음 방문 때 미리 채우려고 기억하고, 전화번호는 저장하지 않는다.
  // 찾은 결과의 열쇠는 이 탭에서만 기억한다(브라우저를 닫으면 다시 입력).
  const me = { get: () => recall('localStorage', 'me'), set: v => store('localStorage', 'me', v) };
  const meKey = { get: () => recall('sessionStorage', 'meKey'), set: v => store('sessionStorage', 'meKey', v) };
  async function ask(body) {
    const r = await fetch('api/me', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body), cache: 'no-store' });
    if (r.status === 401) { location.reload(); throw new Error('로그인 만료'); }
    return { status: r.status, data: await r.json().catch(() => ({})) };
  }
  let person = null;

  function setTab(name) {
    document.querySelectorAll('.tabs a').forEach(a => {
      const on = a.dataset.tab === name;
      a.classList.toggle('on', on);
      if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
  }

  /* ───── 내 사진 찾기 ───── */
  function renderFind() {
    document.body.classList.remove('has-bar');
    const last = me.get();
    app.innerHTML = `<section class="invitation-grid">
      <div class="hero">
        <h1><img src="assets/bit-logo.png" alt="BIT"><em>20주년 홈커밍 포토앨범</em></h1>
        <div class="anniversary" aria-hidden="true">20<sup>th</sup></div>
        <div class="hero-bottom"><div><span class="micro">행사 일시</span><p>2026.10.30. <span>FRI · 19:00</span></p></div></div>
      </div>
      <aside class="card">
        <div class="section-label">PHOTO ARCHIVE</div>
        <h2>내 사진 찾기</h2>
        <div class="event-details">
          <div>${ic.cal}<span>2026년 10월 30일 금요일<strong>오후 7시</strong></span></div>
          <div>${ic.pin}<span>트라디노이<strong>서울 강남구 도곡로99길 16, 6층</strong></span></div>
          <div>${ic.img}<span>사진 ${site.photoCount.toLocaleString()}장<strong>기수·이름·전화번호 뒷 4자리를 넣으면 내가 나온 사진만 모아드려요</strong></span></div>
        </div>
        <form id="find" novalidate>
          <div class="form-pair">
            <label>기수<select id="cohort" required><option value="" disabled ${last ? '' : 'selected'}>기수 선택</option>${COHORTS.map(c => `<option ${last && last.cohort === c ? 'selected' : ''}>${c}</option>`).join('')}</select></label>
            <label>이름<input id="name" required maxlength="40" autocomplete="name" placeholder="홍길동" value="${esc(last ? last.name : '')}" enterkeyhint="search"></label>
          </div>
          <label class="phone-field">전화번호 뒷 4자리<input id="phone" required inputmode="numeric" pattern="[0-9]*" maxlength="4" autocomplete="off" placeholder="0000" enterkeyhint="search"></label>
          <button class="primary" id="go">내 사진 보기</button>
          <div id="findMsg" role="alert"></div>
        </form>
        <p class="form-note">신청서에 적으신 기수·이름·전화번호로 찾아주세요.</p>
      </aside>
    </section>
    <section class="location">
      <div><div class="section-label">문의</div><h2>포토앨범 오류 / 수정사항이 있나요?</h2><p>${CONTACT.who}에게 말씀해주시면 바로 처리해드릴게요.</p></div>
      <a class="secondary" href="tel:${CONTACT.phone}">${CONTACT.phone}</a>
    </section>
    <details class="privacy"><summary>사진·개인정보 안내</summary><div>
      <p>사진 분류는 명찰과 얼굴을 대조하는 방식으로 운영진의 컴퓨터에서만 진행했으며, 분류에 사용한 얼굴 정보는 이 사이트에 올라가지 않습니다. 이 사이트에는 사진과, 기수·이름·전화번호 뒷 4자리로 사진을 찾기 위한 정보만 있습니다. 전화번호는 본인 확인에만 쓰며, 번호 자체가 아니라 되돌릴 수 없게 변환한 값으로만 서버에 있습니다.</p>
      <p>사진은 행사 참석자 간 공유를 위한 것입니다. 삭제나 비공개를 원하시면 위 연락처로 알려주세요.</p>
      <p>이 사이트와 사이트에 올라간 사진, 기수·이름·전화번호 검색 정보, 그리고 분류에 사용한 얼굴 정보는 공유 기간(30일)이 끝나는 <strong>2026년 12월 7일에 모두 삭제</strong>될 예정입니다. 필요한 사진은 그 전에 저장해주세요.</p>
    </div></details>`;
    document.getElementById('find').addEventListener('submit', async e => {
      e.preventDefault();
      const cohort = document.getElementById('cohort').value;
      const name = cleanName(document.getElementById('name').value);
      const phone = document.getElementById('phone').value.replace(/\D/g, '');
      const msg = document.getElementById('findMsg');
      msg.innerHTML = '';
      if (!cohort || !name || phone.length !== 4) { msg.innerHTML = '<p class="error">기수, 이름, 전화번호 뒷 4자리를 모두 입력해주세요.</p>'; return; }
      await lookup(cohort, name, phone, msg);
    });
  }

  async function lookup(cohort, name, phone, msg) {
    const btn = document.getElementById('go');
    btn.disabled = true; btn.textContent = '찾는 중…';
    let res;
    try { res = await ask({ cohort, name, phone }); } catch (e) { res = { status: 0, data: {} }; }
    if (res.status === 200) {
      person = res.data;
      me.set({ cohort, name });
      meKey.set(person.key);
      renderMe();
      return;
    }
    const cohorts = res.data.cohorts || [];
    if (res.status === 429) {
      msg.innerHTML = '<p class="error">시도가 너무 많아요. 1분 뒤에 다시 입력해주세요.</p>';
    } else if (res.status === 0) {
      msg.innerHTML = '<p class="error">연결이 불안정해요. 잠시 뒤에 다시 시도해주세요.</p>';
    } else if (cohorts.length) {
      msg.innerHTML = `<p class="error">${esc(cohort)} ${esc(name)} 님은 찾지 못했어요. 혹시 ${cohorts.map(c => `<button type="button" data-cohort="${esc(c)}">${esc(c)}</button>`).join(', ')}이신가요?</p>`;
      msg.querySelectorAll('[data-cohort]').forEach(b => b.onclick = () => { document.getElementById('cohort').value = b.dataset.cohort; lookup(b.dataset.cohort, name, phone, msg); });
    } else {
      msg.innerHTML = `<p class="error">기수, 이름, 전화번호 뒷 4자리가 맞는 분을 찾지 못했어요. 다시 확인해주시거나, <a href="#/all" style="text-decoration:underline">전체 사진</a>에서 찾아보시거나, 아래 연락처로 알려주세요.</p>`;
    }
    btn.disabled = false; btn.textContent = '내 사진 보기';
  }

  /* ───── 사진 목록 ───── */
  async function routeMe() {
    setTab('me');
    const saved = meKey.get();
    if (!person && saved) {
      try { person = await j(`api/me?k=${encodeURIComponent(saved)}`); } catch (e) { person = null; meKey.set(null); }
    }
    if (person) renderMe(); else renderFind();
  }
  function renderMe() {
    const list = person.photos.filter(id => byId.has(id));
    renderList(list, 'me', `<div class="who"><div><div class="section-label">MY PHOTOS</div><h1>${esc(person.cohort)} ${esc(person.name)}</h1>
      <p>내가 나온 사진 ${list.length.toLocaleString()}장 · <button class="text-btn" id="notMe" type="button">다른 이름으로 찾기</button></p></div></div>`);
    document.getElementById('notMe').onclick = () => { person = null; meKey.set(null); renderFind(); window.scrollTo(0, 0); };
  }
  function renderAll() {
    setTab('all');
    renderList(photos.map(p => p[0]), 'all', `<div class="section-label">ALL PHOTOS</div><h1>전체 사진</h1><p>행사 사진 ${photos.length.toLocaleString()}장 전부</p>`);
  }
  function tileHTML(id, i) {
    return `<button class="open" type="button" aria-label="사진 ${i + 1} 크게 보기"><img loading="lazy" decoding="async" src="${url('thumb', id)}" alt=""></button><button class="tick" type="button" aria-pressed="${selected.has(id)}" aria-label="사진 ${i + 1} 체크"><i>${ic.check}</i></button>`;
  }
  function renderList(list, ctx, head) {
    Object.assign(view, { list, ctx });
    document.body.classList.add('has-bar');
    app.innerHTML = `<div class="gallery-head">${head}</div>
      <div class="toolbar"><span class="hint">사진을 누르면 크게 보고,<br>동그라미를 누르면 체크돼요.</span><button class="secondary" id="selAll" type="button"></button></div>
      ${list.length ? '<div class="grid" id="grid"></div><div class="more-spin" id="sentinel"></div>' : '<div class="empty">표시할 사진이 없어요.</div>'}
      <div class="actionbar" id="bar"><div class="info"><strong id="barMain"></strong><span id="barSub"></span></div><button class="text-btn" id="barClear" type="button">체크 해제</button><button class="primary" id="barBtn" type="button">다운로드</button></div>`;
    let shown = 0;
    const grid = document.getElementById('grid'), sentinel = document.getElementById('sentinel');
    const more = () => {
      if (!grid) return;
      const frag = document.createDocumentFragment();
      list.slice(shown, shown + PAGE).forEach((id, n) => {
        const t = document.createElement('div');
        t.className = 'tile' + (selected.has(id) ? ' sel' : '');
        t.dataset.id = id; t.dataset.i = shown + n;
        t.innerHTML = tileHTML(id, shown + n);
        frag.appendChild(t);
      });
      grid.appendChild(frag);
      shown = Math.min(list.length, shown + PAGE);
      sentinel.textContent = shown < list.length ? `${shown.toLocaleString()} / ${list.length.toLocaleString()}장` : '';
      if (shown >= list.length && observer) observer.disconnect();
    };
    view.ensure = i => { while (shown <= i && shown < list.length) more(); };
    if (observer) observer.disconnect();
    if (grid) {
      observer = new IntersectionObserver(es => { if (es.some(e => e.isIntersecting)) more(); }, { rootMargin: '900px' });
      more();
      observer.observe(sentinel);
      grid.addEventListener('click', e => {
        const t = e.target.closest('.tile'); if (!t) return;
        if (e.target.closest('.tick')) toggle(t.dataset.id);
        else openViewer(+t.dataset.i);
      });
    }
    document.getElementById('selAll').onclick = () => {
      const all = list.length && list.every(id => selected.has(id));
      list.forEach(id => all ? selected.delete(id) : selected.add(id));
      saveSelection(); syncTiles(); updateBar();
      say(all ? '일괄 해제했어요' : `${list.length}장을 체크했어요`);
    };
    document.getElementById('barClear').onclick = () => { selected.clear(); saveSelection(); syncTiles(); updateBar(); };
    document.getElementById('barBtn').onclick = () => { if (selected.size) openSave(selectedInOrder()); };
    updateBar();
    window.scrollTo(0, 0);
  }
  const selectedInOrder = () => photos.map(p => p[0]).filter(id => selected.has(id));
  function paintTile(t) {
    const on = selected.has(t.dataset.id);
    t.classList.toggle('sel', on);
    t.querySelector('.tick').setAttribute('aria-pressed', on);
  }
  function syncTiles() { document.querySelectorAll('.tile').forEach(paintTile); }
  function toggle(id) {
    selected.has(id) ? selected.delete(id) : selected.add(id);
    saveSelection();
    const t = document.querySelector(`.tile[data-id="${id}"]`);
    if (t) paintTile(t);
    updateBar();
  }
  const bytesOf = ids => ids.reduce((s, id) => s + (byId.get(id)?.[3] || 0), 0);
  function updateBar() {
    const main = document.getElementById('barMain'), sub = document.getElementById('barSub'), btn = document.getElementById('barBtn');
    if (!main) return;
    const n = selected.size;
    const outside = [...selected].filter(id => !view.list.includes(id)).length;
    main.textContent = n ? `${n.toLocaleString()}장 체크됨` : '체크한 사진 없음';
    sub.textContent = n ? `약 ${fmtSize(bytesOf([...selected]))}${outside ? ` · 다른 화면 ${outside}장 포함` : ''}` : '사진을 체크해주세요';
    btn.disabled = !n;
    document.getElementById('barClear').hidden = !n;
    const all = view.list.length && view.list.every(id => selected.has(id));
    document.getElementById('selAll').textContent = all ? '일괄 해제' : `일괄 체크 (${view.list.length.toLocaleString()}장)`;
  }

  /* ───── 크게 보기: 탭·두 번 탭·핀치·휠로 확대, 드래그로 이동, 밀어서 이전/다음 ───── */
  let viewer = null;
  function openViewer(i) {
    const el = document.createElement('div');
    el.className = 'viewer'; el.setAttribute('role', 'dialog'); el.setAttribute('aria-modal', 'true'); el.setAttribute('aria-label', '사진 크게 보기');
    el.innerHTML = `<div class="viewer-top"><button class="icon" id="vClose" type="button" aria-label="목록으로 돌아가기">${ic.back}</button><span class="pos" id="vPos"></span><span id="vCount" style="min-width:44px;text-align:right;font-size:13px"></span></div>
      <div class="viewer-stage" id="vStage"><img id="vImg" alt="" draggable="false"><button class="icon nav-btn prev" type="button" aria-label="이전 사진">${ic.left}</button><button class="icon nav-btn next" type="button" aria-label="다음 사진">${ic.right}</button><div class="zoom-hint" id="vHint">누르거나 두 손가락으로 벌려서 확대</div></div>
      <div class="viewer-bottom"><button class="v-check" id="vCheck" type="button" aria-pressed="false"><i>${ic.check}</i><span>체크</span></button><button class="v-save" id="vSave" type="button">이 사진 저장</button></div>`;
    document.body.appendChild(el);
    document.documentElement.style.overflow = 'hidden';
    const stage = el.querySelector('#vStage'), img = el.querySelector('#vImg'), hint = el.querySelector('#vHint');
    const z = { s: 1, x: 0, y: 0, bw: 1, bh: 1, W: 1, H: 1 };
    const pointers = new Map();
    let gesture = null, lastTap = 0, loadedZoom = false, token = 0;
    const paint = () => {
      img.style.transform = `translate3d(${z.x}px,${z.y}px,0) scale(${z.s})`;
      stage.classList.toggle('zoomed', z.s > 1.01);
    };
    const clamp = () => {
      const w = z.bw * z.s, h = z.bh * z.s;
      z.x = w <= z.W ? (z.W - w) / 2 : Math.min(0, Math.max(z.W - w, z.x));
      z.y = h <= z.H ? (z.H - h) / 2 : Math.min(0, Math.max(z.H - h, z.y));
    };
    const layout = () => {
      const r = stage.getBoundingClientRect();
      const p = byId.get(view.list[viewer.i]);
      const ar = p[1] / p[2];
      z.W = r.width; z.H = r.height;
      z.bw = Math.min(z.W, z.H * ar); z.bh = z.bw / ar;
      img.style.width = z.bw + 'px'; img.style.height = z.bh + 'px';
      z.s = 1; clamp(); paint();
    };
    /* 확대하면 원본 파일로 바꾼다. 받는 동안에는 미리보기를 그대로 보여주고, 실패해도 미리보기가 남는다 */
    const wantZoomTier = () => {
      if (loadedZoom || z.s < 1.3) return;
      loadedZoom = true;
      const t = token, hi = new Image();
      hint.textContent = '원본 불러오는 중…'; hint.style.opacity = 1;
      const done = () => { if (t === token) hint.style.opacity = 0; };
      hi.onload = () => {
        const swap = () => { if (t === token) img.src = hi.src; done(); };
        if (hi.decode) hi.decode().then(swap, swap); else swap();
      };
      hi.onerror = done;
      hi.src = url('original', view.list[viewer.i]);
    };
    const animateTo = (s, cx, cy) => {
      img.classList.add('anim');
      zoomAt(s, cx, cy);
      setTimeout(() => img.classList.remove('anim'), 240);
    };
    function zoomAt(s, cx, cy) {
      s = Math.min(MAX_ZOOM, Math.max(1, s));
      z.x = cx - (cx - z.x) * (s / z.s);
      z.y = cy - (cy - z.y) * (s / z.s);
      z.s = s; clamp(); paint(); wantZoomTier();
    }
    const show = n => {
      viewer.i = Math.max(0, Math.min(view.list.length - 1, n));
      const id = view.list[viewer.i], t = ++token;
      loadedZoom = false;
      img.classList.remove('anim');
      layout();
      img.src = url('thumb', id);
      const pv = new Image();
      pv.onload = () => { if (t === token) img.src = pv.src; };
      pv.src = url('preview', id);
      el.querySelector('#vPos').textContent = `${viewer.i + 1} / ${view.list.length}`;
      paintCheck();
      el.querySelector('.prev').style.visibility = viewer.i > 0 ? '' : 'hidden';
      el.querySelector('.next').style.visibility = viewer.i < view.list.length - 1 ? '' : 'hidden';
      [viewer.i - 1, viewer.i + 1].forEach(k => { if (view.list[k]) new Image().src = url('preview', view.list[k]); });
    };
    const paintCheck = () => {
      const id = view.list[viewer.i], on = selected.has(id), b = el.querySelector('#vCheck');
      b.classList.toggle('on', on);
      b.setAttribute('aria-pressed', on);
      b.querySelector('span').textContent = on ? '체크됨' : '체크';
      el.querySelector('#vCount').textContent = selected.size ? `${selected.size}장 체크` : '';
    };
    viewer = { el, i, show, paintCheck, layout };

    const local = e => { const r = stage.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };
    const pinchState = () => {
      const [a, b] = [...pointers.values()];
      return { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, mx: (a.x + b.x) / 2, my: (a.y + b.y) / 2 };
    };
    stage.addEventListener('pointerdown', e => {
      if (e.target.closest('button')) return;
      try { stage.setPointerCapture(e.pointerId); } catch (_) {}
      const p = local(e);
      pointers.set(e.pointerId, p);
      img.classList.remove('anim');
      if (pointers.size === 1) gesture = { type: 'one', sx: p.x, sy: p.y, lx: p.x, ly: p.y, t: Date.now(), moved: false };
      else if (pointers.size === 2) { const q = pinchState(); gesture = { type: 'pinch', d0: q.d, s0: z.s, mx0: q.mx, my0: q.my, x0: z.x, y0: z.y, moved: true }; }
      e.preventDefault();
    });
    stage.addEventListener('pointermove', e => {
      if (!pointers.has(e.pointerId) || !gesture) return;
      const p = local(e);
      pointers.set(e.pointerId, p);
      if (gesture.type === 'pinch' && pointers.size >= 2) {
        const q = pinchState();
        const s = Math.min(MAX_ZOOM, Math.max(1, gesture.s0 * q.d / gesture.d0));
        z.x = q.mx - (gesture.mx0 - gesture.x0) * (s / gesture.s0);
        z.y = q.my - (gesture.my0 - gesture.y0) * (s / gesture.s0);
        z.s = s; clamp(); paint(); wantZoomTier();
      } else if (gesture.type === 'one') {
        const dx = p.x - gesture.sx, dy = p.y - gesture.sy;
        if (Math.hypot(dx, dy) > 10) gesture.moved = true;
        if (z.s > 1.01) { z.x += p.x - gesture.lx; z.y += p.y - gesture.ly; clamp(); paint(); }
        else if (gesture.moved && Math.abs(dx) > Math.abs(dy)) { clamp(); z.x += dx; paint(); }
        gesture.lx = p.x; gesture.ly = p.y;
      }
    });
    const endPointer = e => {
      if (!pointers.has(e.pointerId)) return;
      const p = local(e);
      pointers.delete(e.pointerId);
      if (!gesture) return;
      if (pointers.size === 1) {   /* 두 손가락 중 하나만 뗐을 때는 남은 손가락으로 이어서 이동 */
        const q = [...pointers.values()][0];
        gesture = { type: 'one', sx: q.x, sy: q.y, lx: q.x, ly: q.y, t: 0, moved: true };
        return;
      }
      if (pointers.size) return;
      const g = gesture; gesture = null;
      if (e.type === 'pointercancel') { clamp(); paint(); return; }
      if (z.s <= 1.01) {
        const dx = p.x - g.sx, dy = p.y - (g.sy ?? p.y);
        if (g.type === 'one' && g.moved && g.t && Math.abs(dx) > 50 && Math.abs(dx) > Math.abs(dy)) { show(viewer.i + (dx < 0 ? 1 : -1)); return; }
        z.s = 1; img.classList.add('anim'); clamp(); paint(); setTimeout(() => img.classList.remove('anim'), 240);
      }
      if (g.type === 'one' && !g.moved && g.t && Date.now() - g.t < 400) {
        const now = Date.now();
        if (now - lastTap < 320) return;     /* 두 번 탭해도 한 번으로 처리해 확대가 바로 풀리지 않게 한다 */
        lastTap = now;
        if (z.s > 1.01) animateTo(1, p.x, p.y);
        else if (p.x >= z.x && p.x <= z.x + z.bw && p.y >= z.y && p.y <= z.y + z.bh) animateTo(TAP_ZOOM, p.x, p.y);
      }
    };
    stage.addEventListener('pointerup', endPointer);
    stage.addEventListener('pointercancel', endPointer);
    stage.addEventListener('wheel', e => { e.preventDefault(); const p = local(e); zoomAt(z.s * Math.exp(-e.deltaY * 0.0022), p.x, p.y); }, { passive: false });
    ['gesturestart', 'gesturechange'].forEach(n => stage.addEventListener(n, e => e.preventDefault()));

    history.pushState({ viewer: true }, '');
    el.querySelector('#vClose').onclick = () => history.back();
    el.querySelector('.prev').onclick = () => show(viewer.i - 1);
    el.querySelector('.next').onclick = () => show(viewer.i + 1);
    el.querySelector('#vCheck').onclick = () => { toggle(view.list[viewer.i]); paintCheck(); };
    el.querySelector('#vSave').onclick = () => openSave([view.list[viewer.i]]);
    show(i);
    setTimeout(() => { if (!loadedZoom) hint.style.opacity = 0; }, 2600);
    el.querySelector('#vClose').focus({ preventScroll: true });
  }
  function closeViewer() {
    if (!viewer) return;
    const i = viewer.i;
    viewer.el.remove(); viewer = null;
    document.documentElement.style.overflow = '';
    if (view.ensure) view.ensure(i);
    syncTiles(); updateBar();
    const t = document.querySelector(`.tile[data-i="${i}"]`);
    if (t) {
      const r = t.getBoundingClientRect();
      if (r.top < 130 || r.bottom > innerHeight - 90) t.scrollIntoView({ block: 'center' });
    }
  }
  window.addEventListener('resize', () => { if (viewer) viewer.layout(); });
  document.addEventListener('keydown', e => {
    if (sheet && e.key === 'Escape') { closeSheet(); return; }
    if (!viewer) return;
    if (e.key === 'Escape') history.back();
    if (e.key === 'ArrowLeft') viewer.show(viewer.i - 1);
    if (e.key === 'ArrowRight') viewer.show(viewer.i + 1);
  });

  /* ───── 저장 창 ───── */
  let sheet = null, abort = null;
  const fileName = id => `BIT_Homecoming_${String(numberOf.get(id)).padStart(4, '0')}.jpg`;
  const itemsOf = ids => ids.map(id => ({ id, url: url('original', id), name: fileName(id), bytes: byId.get(id)?.[3] || 0, taken: byId.get(id)?.[4] || '' }));
  function closeSheet() {
    if (abort) abort.abort();
    abort = null;
    if (sheet) sheet.remove();
    sheet = null;
  }
  function sheetShell(html) {
    if (sheet) sheet.remove();
    sheet = document.createElement('div');
    sheet.className = 'sheet-wrap';
    sheet.innerHTML = `<div class="sheet" role="dialog" aria-modal="true" aria-labelledby="sheetTitle">${html}</div>`;
    sheet.addEventListener('click', e => { if (e.target === sheet) closeSheet(); });
    document.body.appendChild(sheet);
    sheet.querySelectorAll('[data-close]').forEach(c => c.onclick = closeSheet);
    return sheet;
  }
  function openSave(ids) {
    const items = itemsOf(ids), n = items.length, size = fmtSize(bytesOf(ids));
    const big = bytesOf(ids) > 300 * 1e6 ? '<p>용량이 커요. 와이파이에서 받으시길 권해드려요.</p>' : '';
    let opts = '';
    if (S.isIOS && S.canShareFiles()) {
      opts = `<button class="primary" data-m="ios"><span>사진 앱에 저장</span><small>${n > S.IOS_BATCH ? `${S.IOS_BATCH}장씩 나눠서 저장해요` : '공유 창에서 ‘이미지 저장’을 눌러주세요'}</small></button>
              <button class="secondary" data-m="zip"><span>ZIP 파일로 받기</span><small>파일 앱에 저장돼요</small></button>`;
    } else if (S.isAndroid) {
      opts = `<button class="primary" data-m="seq"><span>갤러리에 저장</span><small>한 장씩 내려받아 ‘다운로드’ 앨범에 들어가요</small></button>
              <button class="secondary" data-m="zip"><span>ZIP 파일로 받기</span><small>내 파일 앱에서 압축을 풀 수 있어요</small></button>`;
    } else {
      opts = `<button class="primary" data-m="${n === 1 ? 'seq' : 'zip'}"><span>${n === 1 ? '사진 파일로 받기' : 'ZIP 파일로 받기'}</span></button>`;
      if (n > 1 && n <= 5) opts += `<button class="secondary" data-m="seq"><span>사진 파일로 바로 받기</span></button>`;
    }
    const inapp = S.inApp ? '<p class="error">지금 앱 안의 브라우저에서 보고 있어요. 저장이 안 되면 위의 안내대로 Safari나 Chrome에서 열어주세요.</p>' : '';
    sheetShell(`<div class="section-label">DOWNLOAD</div><h2 id="sheetTitle">사진 ${n.toLocaleString()}장 다운로드</h2>
      <p>원본 화질 · 약 ${size}</p>${big}${inapp}<div class="opt">${opts}</div><button class="link" data-close>닫기</button>`);
    sheet.querySelectorAll('[data-m]').forEach(b => b.onclick = () => {
      if (b.dataset.m === 'ios') iosFlow(items);
      if (b.dataset.m === 'seq') seqFlow(items);
      if (b.dataset.m === 'zip') zipFlow(items);
    });
  }
  function progressShell(title, note) {
    sheetShell(`<div class="section-label">SAVING</div><h2 id="sheetTitle">${esc(title)}</h2><p id="pNote">${esc(note || '')}</p>
      <div class="bar"><i id="pBar"></i></div><div class="progress-note" id="pText" aria-live="polite"></div><div class="opt" id="pActions"></div><button class="link" data-close>그만두기</button>`);
    return {
      set(done, total, text) { const b = sheet?.querySelector('#pBar'); if (b) b.style.width = (100 * done / Math.max(total, 1)) + '%'; const t = sheet?.querySelector('#pText'); if (t) t.textContent = text; },
      actions: () => sheet?.querySelector('#pActions'),
    };
  }
  function doneSheet(text, sub, items) {
    sheetShell(`<div class="section-label">DONE</div><h2 id="sheetTitle">${esc(text)}</h2><p>${esc(sub || '')}</p><div class="opt"><button class="primary" data-close>확인</button><button class="secondary" id="clearDone">받은 사진 체크 해제</button></div>`);
    sheet.querySelector('#clearDone').onclick = () => {
      items.forEach(i => selected.delete(i.id));
      saveSelection(); syncTiles(); updateBar();
      if (viewer) viewer.paintCheck();
      closeSheet();
    };
  }
  function failSheet(err, items) {
    if (err && err.name === 'AbortError') return;
    sheetShell(`<div class="section-label">ERROR</div><h2 id="sheetTitle">저장하지 못했어요</h2><p>네트워크가 끊겼거나 휴대폰 메모리가 부족할 수 있어요. 사진을 조금 줄여서 다시 시도해주세요. 체크는 그대로 남아 있어요.</p>
      <div class="opt"><button class="primary" id="again">다시 시도</button></div><button class="link" data-close>닫기</button>`);
    sheet.querySelector('#again').onclick = () => openSave(items.map(i => i.id));
  }

  /* 아이폰: 묶음을 미리 받아둔 뒤 사용자가 누르는 순간 공유 창을 연다 */
  async function iosFlow(items) {
    const batches = [];
    for (let i = 0; i < items.length; i += S.IOS_BATCH) batches.push(items.slice(i, i + S.IOS_BATCH));
    abort = new AbortController();
    const signal = abort.signal;
    const ui = progressShell('사진 앱에 저장', batches.length > 1 ? `${batches.length}번에 나눠서 저장해요. 공유 창에서 ‘이미지 저장’을 눌러주세요.` : '공유 창에서 ‘이미지 저장’을 눌러주세요.');
    let saved = 0;
    try {
      for (let b = 0; b < batches.length; b++) {
        const batch = batches[b];
        const files = await S.asFiles(batch, d => ui.set(saved + d, items.length, `${b + 1}/${batches.length}번째 묶음 준비 중 · ${saved + d}/${items.length}장`), signal);
        const a = ui.actions(); if (!a) return;
        ui.set(saved + batch.length, items.length, `${b + 1}/${batches.length}번째 묶음 준비 완료`);
        await new Promise((resolve, reject) => {
          a.innerHTML = `<button class="primary" id="shareNow">${batches.length > 1 ? `${b + 1}번째 묶음 저장하기` : '저장하기'} (${batch.length}장)</button>`;
          a.querySelector('#shareNow').onclick = async () => {
            try { await navigator.share({ files }); a.innerHTML = ''; resolve(); }
            catch (e) { if (e.name === 'AbortError') ui.set(saved + batch.length, items.length, '취소했어요. 저장하려면 다시 눌러주세요.'); else reject(e); }
          };
        });
        saved += batch.length;
      }
      abort = null;
      doneSheet(`${items.length.toLocaleString()}장을 저장했어요`, '사진 앱에서 확인해보세요.', items);
    } catch (e) { abort = null; failSheet(e, items); }
  }

  /* 갤럭시: 한 장씩 저장. 첫 저장 때 '여러 파일 허용'을 물어볼 수 있다 */
  async function seqFlow(items) {
    abort = new AbortController();
    const signal = abort.signal;
    const ui = progressShell('저장 중', items.length > 1 ? '‘여러 파일 다운로드’를 물어보면 허용을 눌러주세요. 끝날 때까지 이 화면을 켜두세요.' : '');
    try {
      for (let i = 0; i < items.length; i++) {
        const blob = await S.fetchRetry(items[i].url, signal);
        S.saveBlob(blob, items[i].name);
        ui.set(i + 1, items.length, `${i + 1}/${items.length}장`);
        await new Promise(r => setTimeout(r, S.ANDROID_GAP));
      }
      abort = null;
      doneSheet(`${items.length.toLocaleString()}장을 저장했어요`, S.isAndroid ? '갤러리의 ‘다운로드’(Download) 앨범을 확인해보세요.' : '다운로드 폴더를 확인해보세요.', items);
    } catch (e) { abort = null; failSheet(e, items); }
  }

  /* ZIP: 휴대폰 메모리를 고려해 큰 묶음은 여러 파일로 나눈다 */
  async function zipFlow(items) {
    const parts = S.splitBySize(items, S.ZIP_PART);
    abort = new AbortController();
    const signal = abort.signal;
    const ui = progressShell('ZIP 파일 만드는 중', parts.length > 1 ? `용량이 커서 ${parts.length}개 파일로 나눠요. 이 화면을 켜두세요.` : '이 화면을 켜두세요.');
    let total = 0;
    try {
      for (let p = 0; p < parts.length; p++) {
        const part = parts[p];
        const entries = await S.fetchEntries(part, d => ui.set(total + d, items.length, `${total + d}/${items.length}장 받는 중`), signal);
        total += part.length;
        const name = parts.length > 1 ? `BIT_Homecoming_${p + 1}of${parts.length}.zip` : 'BIT_Homecoming.zip';
        const blob = S.zipBlob(entries);
        if (S.isIOS) {
          const a = ui.actions(); if (!a) return;
          ui.set(total, items.length, `${p + 1}/${parts.length}번째 파일 준비 완료`);
          await new Promise(res => {
            a.innerHTML = `<button class="primary" id="zipNow">${name} 받기</button>`;
            a.querySelector('#zipNow').onclick = () => { S.saveBlob(blob, name); a.innerHTML = ''; res(); };
          });
        } else {
          S.saveBlob(blob, name);
          await new Promise(r => setTimeout(r, 800));
        }
      }
      abort = null;
      doneSheet('ZIP 파일을 받았어요', S.isIOS ? '파일 앱의 다운로드 폴더에서 눌러 압축을 풀 수 있어요.' : '다운로드 폴더에서 압축을 풀어주세요.', items);
    } catch (e) { abort = null; failSheet(e, items); }
  }

  /* ───── 앱 내 브라우저 안내 ───── */
  function inAppBanner() {
    if (!S.inApp) return;
    const el = document.getElementById('inapp');
    const here = location.href;
    if (/KAKAOTALK/i.test(navigator.userAgent)) {
      el.innerHTML = `<span>카카오톡 안에서는 사진 저장이 잘 안 돼요.</span><a href="kakaotalk://web/openExternal?url=${encodeURIComponent(here)}">기본 브라우저로 열기</a>`;
    } else if (S.isAndroid) {
      el.innerHTML = `<span>앱 안의 브라우저에서는 저장이 잘 안 돼요.</span><a href="intent://${here.replace(/^https?:\/\//, '')}#Intent;scheme=https;package=com.android.chrome;end">Chrome으로 열기</a>`;
    } else {
      el.innerHTML = `<span>앱 안의 브라우저에서는 저장이 잘 안 돼요. 메뉴에서 ‘Safari로 열기’를 눌러주세요.</span>`;
    }
    el.hidden = false;
  }

  /* ───── 라우팅 ───── */
  function route() {
    if (!site) return;
    closeSheet(); closeViewer();
    if (location.hash === '#/all') renderAll();
    else routeMe();
    app.focus({ preventScroll: true });
  }
  window.addEventListener('hashchange', route);
  window.addEventListener('popstate', () => { if (viewer && !(history.state && history.state.viewer)) closeViewer(); });

  (async function init() {
    inAppBanner();
    try {
      [site, photos] = await Promise.all([j('data/site.json'), j('data/photos.json')]);
      byId = new Map(photos.map(p => [p[0], p]));
      numberOf = new Map(photos.map((p, i) => [p[0], i + 1]));
      route();
    } catch (e) {
      app.innerHTML = '<div class="empty">사진 정보를 불러오지 못했어요. 새로고침 해주세요.</div>';
    }
  })();
})();
