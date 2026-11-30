// 수식 조각이 KaTeX로 렌더되는지 센다. node bench/katex_rate.mjs <segments.json> <katex.mjs 경로>
// segments.json: {"이름": [{"tex": "...", "display": true}, ...]} → stdout {"이름": {"n", "ok", "failed": [처음 몇 개]}}
import fs from 'node:fs';
import { pathToFileURL } from 'node:url';
const [, , segPath, katexPath] = process.argv;
const katex = (await import(pathToFileURL(katexPath).href)).default;
const data = JSON.parse(fs.readFileSync(segPath, 'utf8'));
const out = {};
for (const [key, segs] of Object.entries(data)) {
  let ok = 0;
  const failed = [];
  for (const s of segs) {
    try {
      katex.renderToString(s.tex, { throwOnError: true, displayMode: !!s.display, strict: 'ignore', trust: false });
      ok++;
    } catch (e) {
      if (failed.length < 5) failed.push({ tex: s.tex.slice(0, 160), error: String(e.message).slice(0, 160) });
    }
  }
  out[key] = { n: segs.length, ok, failed };
}
console.log(JSON.stringify(out));
