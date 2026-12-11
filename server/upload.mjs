// data/dist/photos를 R2 버킷에 올린다. 중단해도 다시 실행하면 이어서 올린다.
// 사용: node server/upload.mjs 버킷이름
import { spawn } from 'node:child_process';
import { appendFileSync, existsSync, readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';

const bucket = process.argv[2];
if (!bucket) {
  console.error('사용: node server/upload.mjs 버킷이름');
  process.exit(1);
}
const dist = new URL('../data/dist/', import.meta.url).pathname;
const log = new URL(`../data/uploaded-${bucket}.txt`, import.meta.url).pathname;
const done = new Set(existsSync(log) ? readFileSync(log, 'utf8').split('\n') : []);
const todo = ['thumb', 'preview', 'original']
  .flatMap(kind => readdirSync(join(dist, 'photos', kind)).filter(f => f.endsWith('.jpg')).map(f => `photos/${kind}/${f}`))
  .filter(k => !done.has(k));
console.log(`이번에 올릴 파일 ${todo.length}개`);

const put = key => new Promise(resolve => {
  const p = spawn('npx', ['wrangler', 'r2', 'object', 'put', `${bucket}/${key}`, '--file', join(dist, key), '--content-type', 'image/jpeg', '--remote'], { stdio: 'ignore' });
  p.on('close', code => resolve(code === 0));
});

let next = 0, failed = 0;
const worker = async () => {
  while (next < todo.length) {
    const key = todo[next++];
    let ok = false;
    for (let attempt = 0; attempt < 3 && !ok; attempt++) ok = await put(key);
    if (ok) appendFileSync(log, key + '\n'); else { failed++; console.error('실패', key); }
  }
};
await Promise.all(Array.from({ length: 8 }, worker));
console.log(failed ? `실패 ${failed}개. 다시 실행하면 실패한 것만 올려요.` : '완료');
process.exit(failed ? 1 : 0);
