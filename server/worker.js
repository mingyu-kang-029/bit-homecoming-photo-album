import { SALT, PEOPLE, NAMES } from '../data/people.gen.js';
// 모든 요청을 비밀번호로 막는다. 로그인 화면의 꾸밈 파일(/assets, /style.css)만 예외다.
const COOKIE = 'bit_session';
// 브라우저를 닫으면 사라지는 쿠키를 쓰고, 닫지 않아도 3시간이 지나면 다시 묻는다
const SESSION_SECONDS = 3 * 3600;
const PHOTO = /^\/photos\/(thumb|preview|original)\/[0-9a-f]{14}\.jpg$/;
const PUBLIC = /^\/(assets\/[\w.-]+|style\.css)$/;
const enc = new TextEncoder();

const hmacKey = secret => crypto.subtle.importKey('raw', enc.encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign', 'verify']);
const hex = buf => [...new Uint8Array(buf)].map(b => b.toString(16).padStart(2, '0')).join('');
const unhex = s => new Uint8Array(s.match(/../g).map(h => parseInt(h, 16)));

// 서명에 비밀번호를 쓰므로, 비밀번호를 바꾸면 기존 로그인은 모두 풀린다.
async function makeToken(secret) {
  const exp = Math.floor(Date.now() / 1000) + SESSION_SECONDS;
  const sig = await crypto.subtle.sign('HMAC', await hmacKey(secret), enc.encode('session|' + exp));
  return `${exp}.${hex(sig)}`;
}

async function validToken(secret, token) {
  const m = /^(\d+)\.([0-9a-f]{64})$/.exec(token || '');
  if (!m || Number(m[1]) < Date.now() / 1000) return false;
  return crypto.subtle.verify('HMAC', await hmacKey(secret), unhex(m[2]), enc.encode('session|' + m[1]));
}

async function samePassword(a, b) {
  const key = await hmacKey('compare');
  const sig = await crypto.subtle.sign('HMAC', key, enc.encode(a));
  return crypto.subtle.verify('HMAC', key, sig, enc.encode(b));
}

const readCookie = (req, name) => {
  for (const part of (req.headers.get('cookie') || '').split(';')) {
    const [k, ...v] = part.trim().split('=');
    if (k === name) return v.join('=');
  }
  return null;
};

function withHeaders(res) {
  const r = new Response(res.body, res);
  r.headers.set('X-Robots-Tag', 'noindex, nofollow');
  r.headers.set('Referrer-Policy', 'no-referrer');
  r.headers.set('X-Content-Type-Options', 'nosniff');
  return r;
}

function loginPage(message, status) {
  const error = message ? `<p class="error" role="alert">${message}</p>` : '';
  return new Response(`<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>BIT 20주년 홈커밍 사진</title><meta name="robots" content="noindex,nofollow">
<link rel="icon" href="/assets/favicon.svg">
<link rel="stylesheet" href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/static/pretendard.min.css">
<link rel="stylesheet" href="/style.css"></head><body>
<header class="site-header"><span class="brand"><img src="/assets/bit-logo.png" alt="BIT Business Innovation Track"></span><span class="header-label">BIT 20주년 홈커밍</span></header>
<main><section class="invitation-grid">
<div class="hero"><h1><img src="/assets/bit-logo.png" alt="BIT"><em>20주년 홈커밍 포토앨범</em></h1>
<div class="anniversary" aria-hidden="true">20<sup>th</sup></div>
<div class="hero-bottom"><div><span class="micro">행사 일시</span><p>2026.10.30. <span>FRI · 19:00</span></p></div></div></div>
<aside class="card"><div class="section-label">PHOTO ARCHIVE</div><h2>BIT 20주년 홈커밍 사진</h2>
<form method="post" action="/login" class="login-form"><label>비밀번호<input type="password" name="password" inputmode="numeric" required maxlength="200" autocomplete="current-password" autofocus enterkeyhint="go"></label>
<button class="primary">사진 보러 가기</button>${error}</form>
<p class="form-note">운영진이 전달드린 비밀번호를 입력해주세요.</p></aside>
</section></main>
<footer><span>BIT <span class="footer-light">· 2007 — 2026</span></span><span>BIT 20주년 홈커밍</span></footer>
</body></html>`, { status, headers: { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store' } });
}

async function login(request, env) {
  if (env.LOGIN_LIMIT) {
    const ip = request.headers.get('cf-connecting-ip') || 'unknown';
    const { success } = await env.LOGIN_LIMIT.limit({ key: ip });
    if (!success) return loginPage('시도가 너무 많아요. 1분 뒤에 다시 입력해주세요.', 429);
  }
  let given = '';
  try { given = String((await request.formData()).get('password') || ''); } catch (e) {}
  given = given.normalize('NFC').trim();
  if (!given || !(await samePassword(given, env.SITE_PASSWORD.normalize('NFC').trim()))) {
    return loginPage('비밀번호가 맞지 않아요.', 401);
  }
  const secure = new URL(request.url).protocol === 'https:' ? '; Secure' : '';
  return new Response(null, {
    status: 303,
    headers: {
      location: '/',
      'cache-control': 'no-store',
      'set-cookie': `${COOKIE}=${await makeToken(env.SITE_PASSWORD)}; Path=/; HttpOnly; SameSite=Lax${secure}`,
    },
  });
}

async function photo(request, env, key) {
  if (request.method === 'HEAD') {
    const head = await env.PHOTOS.head(key);
    if (!head) return new Response(null, { status: 404 });
    return new Response(null, { headers: photoHeaders(head) });
  }
  const obj = await env.PHOTOS.get(key, { onlyIf: request.headers });
  if (!obj) return new Response('not found', { status: 404 });
  const headers = photoHeaders(obj);
  return 'body' in obj ? new Response(obj.body, { headers }) : new Response(null, { status: 304, headers });
}

function photoHeaders(obj) {
  const h = new Headers();
  h.set('content-type', 'image/jpeg');
  h.set('etag', obj.httpEtag);
  h.set('content-length', String(obj.size));
  // 사진 주소는 내용의 해시라 바뀌지 않는다. 공용 캐시에는 남기지 않는다.
  h.set('cache-control', 'private, max-age=31536000, immutable');
  return h;
}

// 내 사진 찾기: 기수·이름·전화번호 뒷 4자리가 모두 맞아야 사진 목록을 준다.
// 표는 이 서버 코드 안에만 있어서, 비밀번호를 아는 사람도 통째로 내려받을 수 없다.
const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' } });
const sha = async s => hex(await crypto.subtle.digest('SHA-256', enc.encode(s)));
const clean = s => String(s || '').normalize('NFC').replace(/\s+/g, '');

async function findMe(request, env) {
  if (request.method === 'GET') {
    const k = new URL(request.url).searchParams.get('k') || '';
    const p = /^[0-9a-f]{64}$/.test(k) && PEOPLE[k];
    return p ? json({ key: k, ...p }) : json({}, 404);
  }
  if (env.FIND_LIMIT) {
    const { success } = await env.FIND_LIMIT.limit({ key: request.headers.get('cf-connecting-ip') || 'unknown' });
    if (!success) return json({ error: 'limit' }, 429);
  }
  let b = {};
  try { b = await request.json(); } catch (e) {}
  const cohort = clean(b.cohort), name = clean(b.name), phone = clean(b.phone);
  if (!cohort || !name || !/^\d{4}$/.test(phone)) return json({ error: 'input' }, 400);
  const k = await sha([SALT, cohort, name, phone].join('|'));
  if (PEOPLE[k]) return json({ key: k, ...PEOPLE[k] });
  // 이름과 번호는 맞는데 기수만 다르면 맞는 기수를 알려준다
  return json({ cohorts: NAMES[await sha([SALT, name, phone].join('|'))] || [] }, 404);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = decodeURIComponent(url.pathname);
    if (!env.SITE_PASSWORD) return new Response('사이트 비밀번호가 설정되지 않았습니다.', { status: 503 });
    if (path === '/login' && request.method === 'POST') return withHeaders(await login(request, env));
    const findPost = path === '/api/me' && request.method === 'POST';
    if (!findPost && request.method !== 'GET' && request.method !== 'HEAD') return new Response('method not allowed', { status: 405 });
    if (PUBLIC.test(path)) return withHeaders(await env.ASSETS.fetch(request));

    if (!(await validToken(env.SITE_PASSWORD, readCookie(request, COOKIE)))) {
      const isPage = (request.headers.get('accept') || '').includes('text/html');
      return withHeaders(isPage ? loginPage('', 401) : new Response('unauthorized', { status: 401, headers: { 'cache-control': 'no-store' } }));
    }
    if (path === '/login') return Response.redirect(url.origin + '/', 303);
    if (path === '/api/me') return withHeaders(await findMe(request, env));
    if (PHOTO.test(path)) return withHeaders(await photo(request, env, path.slice(1)));
    if (path.startsWith('/photos/')) return new Response('not found', { status: 404 });
    return withHeaders(await env.ASSETS.fetch(request));
  },
};
