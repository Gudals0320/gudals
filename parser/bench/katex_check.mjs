// 산출물 속 수식이 KaTeX로 렌더되는지 센다. node katex_check.mjs <math.json> <katex 모듈 경로>
import fs from 'node:fs';
import { createRequire } from 'node:module';
const [, , mathPath, katexDir] = process.argv;
const katex = createRequire(katexDir + '/')('katex');
const data = JSON.parse(fs.readFileSync(mathPath, 'utf8'));
const out = {};
for (const [key, segs] of Object.entries(data)) {
  let ok = 0;
  for (const s of segs) {
    try { katex.renderToString(s.replace(/\\tag\{[^}]*\}/g, ''), { throwOnError: true, displayMode: true, strict: 'ignore' }); ok++; } catch {}
  }
  out[key] = { n: segs.length, ok };
}
fs.writeFileSync(mathPath.replace('math.json', 'katex.json'), JSON.stringify(out, null, 1));
console.log(JSON.stringify(out));
