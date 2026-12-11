// dist/photos를 R2에 올린다. 중단해도 다시 실행하면 이어서 올린다.
// 사용: node deploy/upload.mjs [--local] [--dist 경로] [--manifest 경로] [--persist-to 경로]
import { spawn } from 'node:child_process';
import { appendFileSync, existsSync, mkdirSync, readFileSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const arg = (name, fallback) => { const i = process.argv.indexOf(name); return i > 0 ? process.argv[i + 1] : fallback; };
const local = process.argv.includes('--local');
const dist = arg('--dist', join(here, '..', 'dist'));
const manifest = arg('--manifest', join(here, '..', 'work', local ? 'uploaded-local.txt' : 'uploaded.txt'));
const persist = arg('--persist-to');
const BUCKET = process.env.BIT_BUCKET || 'bit-homecoming-photos';
const CONCURRENCY = 8;
const wrangler = join(here, 'node_modules', '.bin', 'wrangler');

mkdirSync(dirname(manifest), { recursive: true });
const done = new Set(existsSync(manifest) ? readFileSync(manifest, 'utf8').split('\n') : []);
const keys = [];
for (const kind of ['thumb', 'preview', 'original']) {
  const dir = join(dist, 'photos', kind);
  if (existsSync(dir)) for (const f of readdirSync(dir)) if (f.endsWith('.jpg')) keys.push(`photos/${kind}/${f}`);
}
const todo = keys.filter(k => !done.has(k));
console.log(`전체 ${keys.length}개, 이미 올림 ${keys.length - todo.length}개, 이번에 ${todo.length}개`);

const put = key => new Promise(resolve => {
  const args = ['r2', 'object', 'put', `${BUCKET}/${key}`, '--file', join(dist, key), '--content-type', 'image/jpeg', local ? '--local' : '--remote'];
  if (persist) args.push('--persist-to', persist);
  let err = '';
  const p = spawn(wrangler, args, { stdio: ['ignore', 'ignore', 'pipe'] });
  p.stderr.on('data', d => { err += d; });
  p.on('close', code => resolve(code === 0 ? null : err.trim().split('\n').slice(-2).join(' ')));
});

let next = 0, ok = 0, failed = 0;
async function worker() {
  while (next < todo.length) {
    const key = todo[next++];
    let err = 'unknown';
    for (let attempt = 0; attempt < 3 && err; attempt++) err = await put(key);
    if (err) { failed++; console.error('실패', key, err); }
    else { appendFileSync(manifest, key + '\n'); ok++; }
    if ((ok + failed) % 25 === 0) console.log(`  ${ok + failed}/${todo.length}`);
  }
}
await Promise.all(Array.from({ length: CONCURRENCY }, worker));
console.log(`완료 ${ok}개, 실패 ${failed}개`);
process.exit(failed ? 1 : 0);
