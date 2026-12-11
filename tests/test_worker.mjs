// 서버 자체 점검: 비밀번호, 세션, 내 사진 찾기(전화번호 뒷 4자리). 실행: node tests/test_worker.mjs
// 진짜 검색 표 대신 가짜 표를 임시 폴더에 만들어 쓴다.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { cpSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const sha = s => createHash('sha256').update(s).digest('hex');
const tmp = mkdtempSync(join(tmpdir(), 'bit-worker-'));
mkdirSync(join(tmp, 'server')); mkdirSync(join(tmp, 'data'));
cpSync(new URL('../server/worker.js', import.meta.url), join(tmp, 'server', 'worker.js'));
const SALT = 'test';
writeFileSync(join(tmp, 'data', 'people.gen.js'), `export const SALT = 'test';
export const PEOPLE = { '${sha(`${SALT}|38기|홍길동|1234`)}': { cohort: '38기', name: '홍길동', photos: ['a'] } };
export const NAMES = { '${sha(`${SALT}|홍길동|1234`)}': ['38기'] };`);
const worker = (await import(join(tmp, 'server', 'worker.js'))).default;

const env = { SITE_PASSWORD: 'test-password', ASSETS: { fetch: async () => new Response('asset') }, PHOTOS: {} };
const call = (path, init = {}) => worker.fetch(new Request('https://x' + path, init), env);

try {
  assert.equal((await call('/data/photos.json')).status, 401, '로그인 전에는 데이터를 못 받는다');
  assert.equal((await call('/assets/bit-logo.png')).status, 200, '로그인 화면 꾸밈 파일은 열린다');
  const bad = await call('/login', { method: 'POST', body: new URLSearchParams({ password: '0000' }) });
  assert.equal(bad.status, 401);
  const ok = await call('/login', { method: 'POST', body: new URLSearchParams({ password: 'test-password' }) });
  assert.equal(ok.status, 303);
  const cookie = ok.headers.get('set-cookie').split(';')[0];
  assert.ok(!/max-age|expires/i.test(ok.headers.get('set-cookie')), '브라우저를 닫으면 풀리는 쿠키');
  assert.equal((await call('/data/photos.json', { headers: { cookie } })).status, 200);
  assert.equal((await call('/data/photos.json', { headers: { cookie: 'bit_session=9999999999.' + '0'.repeat(64) } })).status, 401, '위조한 쿠키는 막는다');

  const find = body => call('/api/me', { method: 'POST', headers: { cookie, 'content-type': 'application/json' }, body: JSON.stringify(body) });
  const hit = await find({ cohort: '38기', name: '홍 길동', phone: '1234' });
  assert.equal(hit.status, 200);
  const person = await hit.json();
  assert.deepEqual(person.photos, ['a']);
  assert.equal((await call('/api/me?k=' + person.key, { headers: { cookie } })).status, 200, '찾은 열쇠로 다시 열 수 있다');
  assert.deepEqual(await (await find({ cohort: '37기', name: '홍길동', phone: '1234' })).json(), { cohorts: ['38기'] }, '기수만 틀리면 맞는 기수를 알려준다');
  assert.deepEqual(await (await find({ cohort: '38기', name: '홍길동', phone: '9999' })).json(), { cohorts: [] }, '번호가 틀리면 아무것도 알려주지 않는다');
  assert.equal((await find({ cohort: '38기', name: '홍길동', phone: '12' })).status, 400);
  assert.equal((await call('/api/me', { method: 'POST', body: '{}' })).status, 401, '로그인 없이 찾기 불가');
  console.log('서버 점검 통과');
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
